import pytest

from tenancy.resolution import slug_from_host


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("acme.localhost", "acme"),
        ("acme.localhost:8000", "acme"),
        ("ACME.Localhost.", "acme"),
        ("localhost", None),
        ("localhost:5173", None),
        ("www.localhost", None),
        ("api.localhost", None),
        ("deep.acme.localhost", None),
        ("acme.example.com", None),
        ("evil-localhost", None),
        ("[::1]", None),
    ],
)
def test_slug_from_host(host, expected):
    assert slug_from_host(host, "localhost") == expected


def test_slug_from_host_with_multi_label_base_domain():
    assert slug_from_host("acme.app.example.com", "app.example.com") == "acme"
    assert slug_from_host("app.example.com", "app.example.com") is None


@pytest.mark.django_db
class TestMiddleware:
    def test_resolves_tenant_from_header(self, api, acme):
        response = api.get("/api/tenant/theme/", HTTP_X_TENANT="acme")
        assert response.status_code == 200
        assert response.json()["tenant"] == "acme"

    def test_resolves_tenant_from_subdomain(self, api, globex):
        response = api.get("/api/tenant/theme/", HTTP_HOST="globex.localhost")
        assert response.status_code == 200
        assert response.json()["tenant"] == "globex"

    def test_header_matching_subdomain_is_fine(self, api, acme):
        response = api.get("/api/tenant/theme/", HTTP_HOST="acme.localhost", HTTP_X_TENANT="acme")
        assert response.status_code == 200

    def test_header_contradicting_subdomain_is_rejected(self, api, acme, globex):
        response = api.get("/api/tenant/theme/", HTTP_HOST="acme.localhost", HTTP_X_TENANT="globex")
        assert response.status_code == 400
        assert "contradicts" in response.json()["detail"]
        assert response.json()["code"] == "tenant_mismatch"

    def test_unknown_tenant_is_404(self, api, acme):
        response = api.get("/api/tenant/theme/", HTTP_X_TENANT="nope")
        assert response.status_code == 404

    def test_inactive_tenant_is_404(self, api, acme):
        acme.is_active = False
        acme.save()
        response = api.get("/api/tenant/theme/", HTTP_X_TENANT="acme")
        assert response.status_code == 404
        # The app knows from the code that its tenant went away, and moves on.
        assert response.json()["code"] == "unknown_tenant"

    def test_no_tenant_is_allowed_through(self, api, db):
        assert api.get("/api/health/").json() == {"status": "ok"}


@pytest.mark.django_db
class TestCurrentTenantEndpoint:
    URL = "/api/tenant/current/"

    def test_main_site_has_no_tenant(self, api):
        assert api.get(self.URL).json() == {"tenant": None, "name": None}

    def test_subdomain_names_the_tenant(self, api, acme):
        response = api.get(self.URL, HTTP_HOST="acme.localhost")
        assert response.json() == {"tenant": "acme", "name": "Acme"}

    def test_header_names_the_tenant(self, api, acme):
        assert api.get(self.URL, HTTP_X_TENANT="acme").json()["tenant"] == "acme"

    def test_unknown_subdomain_is_404(self, api, db):
        assert api.get(self.URL, HTTP_HOST="nope.localhost").status_code == 404

    def test_a_stale_token_does_not_break_it(self, api, acme):
        api.credentials(HTTP_AUTHORIZATION="Bearer not-a-token")
        assert api.get(self.URL, HTTP_HOST="acme.localhost").status_code == 200
