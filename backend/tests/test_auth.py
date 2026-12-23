import pytest
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from tenancy.models import Membership

from .conftest import PASSWORD


def bearer(token, **extra):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}", **extra)
    return client


@pytest.mark.django_db
class TestLogin:
    def test_login_defaults_to_oldest_membership(self, alice, login):
        data = login("alice")
        access = AccessToken(data["access"])
        assert access["tenant"] == "acme"
        assert access["role"] == "owner"
        assert data["tenant"]["slug"] == "acme"
        assert {t["slug"] for t in data["tenants"]} == {"acme", "globex"}

    def test_login_into_specific_tenant(self, alice, login):
        access = AccessToken(login("alice", "globex")["access"])
        assert access["tenant"] == "globex"
        assert access["role"] == "member"

    def test_login_uses_tenant_from_subdomain(self, alice, api):
        response = api.post(
            "/api/auth/login/",
            {"username": "alice", "password": PASSWORD},
            format="json",
            HTTP_HOST="globex.localhost",
        )
        assert AccessToken(response.json()["access"])["tenant"] == "globex"

    def test_refresh_token_has_no_tenant_claim(self, alice, login):
        refresh = RefreshToken(login("alice")["refresh"])
        assert "tenant" not in refresh.payload

    def test_wrong_password(self, alice, api):
        response = api.post(
            "/api/auth/login/", {"username": "alice", "password": "nope"}, format="json"
        )
        assert response.status_code == 401

    def test_user_without_memberships_gets_a_tenantless_session(self, django_user_model, api):
        django_user_model.objects.create_user("loner", password=PASSWORD)
        response = api.post(
            "/api/auth/login/", {"username": "loner", "password": PASSWORD}, format="json"
        )
        assert response.status_code == 200
        data = response.json()
        assert (data["tenant"], data["tenants"]) == (None, [])
        assert "tenant" not in AccessToken(data["access"]).payload

        client = bearer(data["access"])
        # Only the views that opt in accept a tenantless token...
        assert client.get("/api/me/invitations/").status_code == 200
        created = client.post("/api/tenants/", {"slug": "solo", "name": "Solo"}, format="json")
        assert created.status_code == 201
        # ...everything tenant-scoped still refuses it.
        refused = client.get("/api/projects/")
        assert refused.status_code == 401
        assert refused.json()["code"] == "no_tenant_claim"
        assert client.get("/api/members/").status_code == 401
        assert client.get("/api/auth/me/").status_code == 401

    def test_tenantless_user_cannot_name_a_tenant(self, django_user_model, acme, api):
        django_user_model.objects.create_user("loner", password=PASSWORD)
        response = api.post(
            "/api/auth/login/",
            {"username": "loner", "password": PASSWORD, "tenant": "acme"},
            format="json",
        )
        assert response.status_code == 403

    def test_inactive_tenant_is_not_offered(self, alice, globex, login):
        globex.is_active = False
        globex.save()
        assert [t["slug"] for t in login("alice")["tenants"]] == ["acme"]


@pytest.mark.django_db
class TestSsoRefresh:
    def test_one_refresh_token_works_for_every_member_tenant(self, alice, login, api):
        refresh = login("alice", "acme")["refresh"]
        for slug, role in [("globex", "member"), ("acme", "owner")]:
            response = api.post(
                "/api/auth/refresh/", {"refresh": refresh, "tenant": slug}, format="json"
            )
            assert response.status_code == 200
            access = AccessToken(response.json()["access"])
            assert access["tenant"] == slug
            assert access["role"] == role
            assert response.json()["tenant"]["slug"] == slug

    def test_switched_token_reaches_other_tenant(self, alice, login, api):
        refresh = login("alice", "acme")["refresh"]
        access = api.post(
            "/api/auth/refresh/", {"refresh": refresh, "tenant": "globex"}, format="json"
        ).json()["access"]
        me = bearer(access, HTTP_X_TENANT="globex").get("/api/auth/me/")
        assert me.status_code == 200
        assert me.json()["tenant"]["slug"] == "globex"

    def test_cannot_switch_to_non_member_tenant(self, bob, acme, login, api):
        refresh = login("bob")["refresh"]
        response = api.post(
            "/api/auth/refresh/", {"refresh": refresh, "tenant": "acme"}, format="json"
        )
        assert response.status_code == 403

    def test_garbage_refresh_token(self, api, db):
        response = api.post("/api/auth/refresh/", {"refresh": "not-a-jwt"}, format="json")
        assert response.status_code == 401

    def test_access_token_cannot_be_used_as_refresh(self, alice, login, api):
        access = login("alice")["access"]
        response = api.post("/api/auth/refresh/", {"refresh": access}, format="json")
        assert response.status_code == 401

    def test_inactive_user_cannot_refresh(self, alice, login, api):
        refresh = login("alice")["refresh"]
        alice.is_active = False
        alice.save()
        response = api.post("/api/auth/refresh/", {"refresh": refresh}, format="json")
        assert response.status_code == 401


@pytest.mark.django_db
class TestAccessTokenChecks:
    def test_me(self, alice, login):
        data = login("alice", "acme")
        me = bearer(data["access"]).get("/api/auth/me/").json()
        assert me["user"]["username"] == "alice"
        assert me["tenant"] == {
            "slug": "acme",
            "name": "Acme",
            "role": "owner",
            "onboarded": False,
            "requires_two_factor": False,
        }
        assert len(me["tenants"]) == 2

    def test_token_without_tenant_claim_is_rejected(self, alice):
        plain = RefreshToken.for_user(alice).access_token
        response = bearer(str(plain)).get("/api/auth/me/")
        assert response.status_code == 401
        assert response.json()["code"] == "no_tenant_claim"

    def test_revoked_membership_takes_effect_immediately(self, alice, globex, login):
        access = login("alice", "globex")["access"]
        Membership.objects.filter(user=alice, tenant=globex).delete()
        response = bearer(access).get("/api/projects/")
        assert response.status_code == 401
        assert response.json()["code"] == "membership_revoked"

    def test_tampered_tenant_claim_fails_signature(self, alice, login):
        access = login("alice", "acme")["access"]
        header, payload, signature = access.split(".")
        forged = f"{header}.{payload[:-2]}xx.{signature}"
        assert bearer(forged).get("/api/auth/me/").status_code == 401


@pytest.mark.django_db
def test_session_payload_names_the_user(alice, login, api):
    data = login("alice")
    assert data["user"] == {
        "id": alice.pk,
        "username": "alice",
        "email": "alice@example.com",
        "email_verified": False,
        "two_factor": False,
    }
    refreshed = api.post("/api/auth/refresh/", {"refresh": data["refresh"]}, format="json")
    assert refreshed.json()["user"]["username"] == "alice"
