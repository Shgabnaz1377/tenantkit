import pytest

from tenancy.models import TenantTheme

URL = "/api/tenant/theme/"


@pytest.mark.django_db
class TestThemeRead:
    def test_anonymous_read_returns_defaults(self, api, acme):
        data = api.get(URL, HTTP_X_TENANT="acme").json()
        assert data["tenant"] == "acme"
        assert data["tenant_name"] == "Acme"
        assert data["primary_color"] == "#4F46E5"
        assert data["font_family"] == "Inter, system-ui, sans-serif"
        assert data["logo_url"] == ""

    def test_each_tenant_has_its_own_theme(self, api, acme, globex):
        TenantTheme.objects.create(tenant=acme, primary_color="#FF0000")
        TenantTheme.objects.create(tenant=globex, primary_color="#00FF00")
        assert api.get(URL, HTTP_X_TENANT="acme").json()["primary_color"] == "#FF0000"
        assert api.get(URL, HTTP_HOST="globex.localhost").json()["primary_color"] == "#00FF00"

    def test_no_tenant_is_404(self, api, db):
        assert api.get(URL).status_code == 404

    def test_authenticated_read_uses_token_tenant(self, alice, login, api):
        access = login("alice", "globex")["access"]
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
        assert api.get(URL).json()["tenant"] == "globex"


@pytest.mark.django_db
class TestThemeWrite:
    def test_owner_can_update(self, alice, client_for):
        client = client_for("alice", "acme")
        response = client.patch(
            URL,
            {
                "primary_color": "#e11d48",
                "logo_url": "https://cdn.example.com/acme.svg",
                "font_family": "'Fira Sans', sans-serif",
            },
            format="json",
        )
        assert response.status_code == 200, response.content
        data = response.json()
        assert data["primary_color"] == "#E11D48"  # normalised
        assert data["logo_url"] == "https://cdn.example.com/acme.svg"
        assert TenantTheme.objects.get(tenant__slug="acme").font_family == "'Fira Sans', sans-serif"

    def test_plain_member_cannot_update(self, alice, client_for):
        response = client_for("alice", "globex").patch(
            URL, {"primary_color": "#000000"}, format="json"
        )
        assert response.status_code == 403

    def test_anonymous_cannot_update(self, api, acme):
        response = api.patch(URL, {"primary_color": "#000000"}, format="json", HTTP_X_TENANT="acme")
        assert response.status_code == 401

    def test_update_only_touches_own_tenant(self, alice, bob, client_for, api):
        client_for("bob", "globex").patch(URL, {"primary_color": "#123456"}, format="json")
        assert api.get(URL, HTTP_X_TENANT="acme").json()["primary_color"] == "#4F46E5"
        assert api.get(URL, HTTP_X_TENANT="globex").json()["primary_color"] == "#123456"

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("primary_color", "red"),
            ("primary_color", "#12345"),
            ("text_color", "#GGGGGG"),
            ("logo_url", "javascript:alert(1)"),
            ("logo_url", "ftp://example.com/logo.png"),
            ("font_family", "Arial; } body { display:none"),
            ("font_family", "x" * 121),
        ],
    )
    def test_invalid_values_rejected(self, alice, client_for, field, value):
        response = client_for("alice", "acme").patch(URL, {field: value}, format="json")
        assert response.status_code == 400
        assert field in response.json()
