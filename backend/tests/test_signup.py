import pytest
from django.contrib.auth import get_user_model
from django.test import override_settings
from rest_framework_simplejwt.tokens import AccessToken

from projects.models import Project
from tenancy.models import Membership, Tenant

URL = "/api/auth/signup/"
GOOD = {
    "username": "erin",
    "email": "erin@example.com",
    "password": "a-long-unusual-passphrase",
    "tenant_slug": "initech",
    "tenant_name": "Initech",
}


@pytest.mark.django_db
class TestSignup:
    def test_creates_user_tenant_and_owner_membership(self, api):
        response = api.post(URL, GOOD, format="json")
        assert response.status_code == 201, response.content
        data = response.json()
        assert AccessToken(data["access"])["tenant"] == "initech"
        assert AccessToken(data["access"])["role"] == "owner"
        assert data["tenant"]["slug"] == "initech"
        membership = Membership.objects.get(user__username="erin")
        assert membership.tenant.slug == "initech"
        assert membership.role == Membership.Role.OWNER

    def test_new_tenant_is_onboarded(self, api, django_capture_on_commit_callbacks):
        with django_capture_on_commit_callbacks(execute=True):
            api.post(URL, GOOD, format="json")
        tenant = Tenant.objects.get(slug="initech")
        assert tenant.onboarded_at is not None
        assert Project.all_tenants.filter(tenant=tenant).count() == 1

    def test_tokens_work_right_away(self, api):
        access = api.post(URL, GOOD, format="json").json()["access"]
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
        assert api.get("/api/auth/me/").json()["user"]["username"] == "erin"

    def test_weak_password_is_rejected(self, api):
        response = api.post(URL, {**GOOD, "password": "password"}, format="json")
        assert response.status_code == 400
        assert "password" in response.json()
        assert not get_user_model().objects.exists()

    @pytest.mark.parametrize(
        ("field", "value"),
        [("username", "Alice"), ("email", "ALICE@example.com"), ("tenant_slug", "acme")],
    )
    def test_duplicates_are_rejected(self, alice, api, field, value):
        alice.email = "alice@example.com"
        alice.save()
        response = api.post(URL, {**GOOD, field: value}, format="json")
        assert response.status_code == 400
        assert field in response.json()

    @pytest.mark.parametrize("slug", ["www", "Bad Slug", "-x", "a" * 51])
    def test_invalid_or_reserved_slug(self, db, api, slug):
        response = api.post(URL, {**GOOD, "tenant_slug": slug}, format="json")
        assert response.status_code == 400
        assert "tenant_slug" in response.json()

    def test_nothing_is_created_when_tenant_fails(self, db, api, monkeypatch):
        def boom(*args, **kwargs):
            raise RuntimeError("database fell over")

        monkeypatch.setattr("accounts.serializers.create_tenant", boom)
        with pytest.raises(RuntimeError):
            api.post(URL, GOOD, format="json")
        assert not get_user_model().objects.exists()

    @override_settings(SIGNUP_ENABLED=False)
    def test_can_be_disabled(self, db, api):
        assert api.post(URL, GOOD, format="json").status_code == 404
