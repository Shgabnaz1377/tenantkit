"""API keys: making them, using them, and their limits."""

from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apikeys.models import ApiKey
from audit.models import AuditEvent
from tenancy.models import Membership, Tenant

from .conftest import PASSWORD

KEYS = "/api/api-keys/"
PROJECTS = "/api/projects/"


def make_key(session, **body):
    response = session.post(KEYS, {"name": "CI", **body}, format="json")
    assert response.status_code == 201, response.content
    return response.json()


def with_key(key, **headers):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Api-Key {key}", **headers)
    return client


@pytest.mark.django_db
class TestMaking:
    def test_shows_the_key_once_and_stores_only_a_hash(self, alice, client_for, acme):
        session = client_for("alice", "acme")
        body = make_key(session, read_only=False)
        assert body["key"].startswith(f"tk_{body['prefix']}_")
        stored = ApiKey.all_tenants.get(pk=body["id"])
        assert body["key"] not in stored.key_hash
        listed = session.get(KEYS).json()
        assert [k["name"] for k in listed] == ["CI"]
        assert "key" not in listed[0] and "key_hash" not in listed[0]
        assert AuditEvent.all_tenants.filter(tenant=acme, action="api_key.created").exists()

    def test_members_see_their_own_admins_see_all(self, alice, bob, acme, client_for):
        Membership.objects.create(user=bob, tenant=acme, role="member")
        make_key(client_for("alice", "acme"))
        bobs = client_for("bob", "acme")
        make_key(bobs, name="bob's")
        assert [k["name"] for k in bobs.get(KEYS).json()] == ["bob's"]
        names = {k["name"]: k["is_yours"] for k in client_for("alice", "acme").get(KEYS).json()}
        assert names == {"CI": True, "bob's": False}

    def test_members_cannot_revoke_others_keys_admins_can(self, alice, bob, acme, client_for):
        Membership.objects.create(user=bob, tenant=acme, role="member")
        alices = make_key(client_for("alice", "acme"))
        bobs = make_key(client_for("bob", "acme"), name="bob's")
        assert client_for("bob", "acme").delete(f"{KEYS}{alices['id']}/").status_code == 404
        assert client_for("alice", "acme").delete(f"{KEYS}{bobs['id']}/").status_code == 204
        event = AuditEvent.all_tenants.get(tenant=acme, action="api_key.revoked")
        assert event.data == {"name": "bob's", "owner": "bob"}

    def test_limit_per_user(self, alice, client_for, settings):
        settings.API_KEYS_PER_USER = 2
        session = client_for("alice", "acme")
        make_key(session)
        make_key(session)
        assert session.post(KEYS, {"name": "x"}, format="json").status_code == 400

    def test_keys_are_per_tenant(self, alice, client_for):
        make_key(client_for("alice", "acme"))
        assert client_for("alice", "globex").get(KEYS).json() == []


@pytest.mark.django_db
class TestUsing:
    def test_reads_the_keys_tenant_as_its_user(self, alice, client_for, acme):
        key = make_key(client_for("alice", "acme"))["key"]
        response = with_key(key).get(PROJECTS)
        assert response.status_code == 200
        assert ApiKey.all_tenants.get().last_used_at is not None

    def test_read_only_keys_cannot_write(self, alice, client_for):
        key = make_key(client_for("alice", "acme"))["key"]
        response = with_key(key).post(PROJECTS, {"name": "From a script"}, format="json")
        assert response.status_code == 403
        assert response.json()["code"] == "api_key_read_only"

    def test_read_write_keys_write_as_their_user(self, alice, client_for, acme):
        key = make_key(client_for("alice", "acme"), read_only=False)["key"]
        response = with_key(key).post(PROJECTS, {"name": "From a script"}, format="json")
        assert response.status_code == 201
        event = AuditEvent.all_tenants.get(tenant=acme, action="project.created")
        assert event.actor_username == "alice"

    def test_never_reaches_another_tenant(self, alice, client_for):
        key = make_key(client_for("alice", "acme"))["key"]
        response = with_key(key, HTTP_X_TENANT="globex").get(PROJECTS)
        assert response.status_code == 401
        assert response.json()["code"] == "tenant_mismatch"

    @pytest.mark.parametrize(
        ("method", "path"),
        [
            ("get", "/api/auth/2fa/"),
            ("get", "/api/auth/sessions/"),
            ("get", "/api/auth/account/export/"),
            ("get", KEYS),
            ("post", KEYS),
            ("get", "/api/tenants/"),
            ("get", "/api/auth/me/"),
            ("get", "/api/members/"),
            ("post", "/api/invitations/"),
            ("get", "/api/tenant/export/"),
            ("post", "/api/tenant/close/"),
            ("patch", "/api/tenant/theme/"),
        ],
    )
    def test_never_manages_the_account_or_keys(self, alice, client_for, method, path):
        key = make_key(client_for("alice", "acme"), read_only=False)["key"]
        response = getattr(with_key(key), method)(path, {"name": "x"}, format="json")
        assert response.status_code == 403
        assert response.json()["code"] == "api_key_not_allowed"

    def test_wrong_or_malformed_keys(self, alice, client_for):
        key = make_key(client_for("alice", "acme"))["key"]
        for bad in (key[:-1] + ("A" if key[-1] != "A" else "B"), "tk_short_x", "nonsense"):
            response = with_key(bad).get(PROJECTS)
            assert response.status_code == 401
            assert response.json()["code"] == "api_key_invalid"
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION="Api-Key")
        assert client.get(PROJECTS).status_code == 401

    def test_expired(self, alice, client_for):
        key = make_key(client_for("alice", "acme"), expires_in_days=1)["key"]
        ApiKey.all_tenants.update(expires_at=timezone.now() - timedelta(seconds=1))
        assert with_key(key).get(PROJECTS).json()["code"] == "api_key_expired"

    def test_dies_when_its_user_leaves_and_stays_dead_on_rejoining(
        self, alice, bob, acme, client_for
    ):
        Membership.objects.create(user=bob, tenant=acme, role="member")
        key = make_key(client_for("bob", "acme"))["key"]
        Membership.objects.filter(user=bob, tenant=acme).delete()
        assert not ApiKey.all_tenants.exists()
        Membership.objects.create(user=bob, tenant=acme, role="member")
        assert with_key(key).get(PROJECTS).status_code == 401

    def test_password_change_revokes_keys(self, alice, client_for):
        session = client_for("alice", "acme")
        key = make_key(session)["key"]
        session.post(
            "/api/auth/password/",
            {"current_password": PASSWORD, "new_password": "another-passphrase-88"},
            format="json",
        )
        assert with_key(key).get(PROJECTS).status_code == 401

    def test_reads_the_audit_log_for_admins(self, alice, client_for):
        key = make_key(client_for("alice", "acme"))["key"]
        assert with_key(key).get("/api/audit/").status_code == 200

    def test_stops_when_the_tenant_closes(self, alice, acme, client_for):
        key = make_key(client_for("alice", "acme"))["key"]
        Tenant.objects.filter(pk=acme.pk).update(is_active=False)
        assert with_key(key).get(PROJECTS).status_code == 401

    def test_revoked_keys_stop(self, alice, client_for):
        session = client_for("alice", "acme")
        body = make_key(session)
        session.delete(f"{KEYS}{body['id']}/")
        assert with_key(body["key"]).get(PROJECTS).status_code == 401

    def test_the_account_password_is_not_a_key(self, alice):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Api-Key {PASSWORD}")
        assert client.get(PROJECTS).status_code == 401


@pytest.mark.django_db
def test_exports_list_keys_without_secrets(alice, client_for):
    session = client_for("alice", "acme")
    body = make_key(session)
    tenant_doc = session.get("/api/tenant/export/").json()
    assert [k["name"] for k in tenant_doc["api_keys"]] == ["CI"]
    account_doc = session.get("/api/auth/account/export/").json()
    assert [(k["tenant"], k["prefix"]) for k in account_doc["api_keys"]] == [
        ("acme", body["prefix"])
    ]
    stored = ApiKey.all_tenants.get().key_hash
    assert stored not in str(tenant_doc) and stored not in str(account_doc)


@pytest.mark.django_db
class TestRenaming:
    def test_renames_your_key_and_logs_it(self, alice, client_for):
        session = client_for("alice", "acme")
        body = make_key(session, name="CI")
        response = session.patch(f"{KEYS}{body['id']}/", {"name": "  Nightly  "}, format="json")
        assert response.status_code == 200, response.content
        assert response.json()["name"] == "Nightly"
        assert response.json()["prefix"] == body["prefix"]
        event = AuditEvent.all_tenants.get(action="api_key.renamed")
        assert event.data == {"from": "CI", "to": "Nightly"}
        # The key itself still works.
        assert with_key(body["key"]).get(PROJECTS).status_code == 200

    def test_the_same_name_logs_nothing(self, alice, client_for):
        session = client_for("alice", "acme")
        body = make_key(session, name="CI")
        response = session.patch(f"{KEYS}{body['id']}/", {"name": "CI"}, format="json")
        assert response.status_code == 200
        assert not AuditEvent.all_tenants.filter(action="api_key.renamed").exists()

    def test_a_name_is_required(self, alice, client_for):
        session = client_for("alice", "acme")
        body = make_key(session)
        for bad in ({"name": "   "}, {}, {"name": "x" * 101}):
            response = session.patch(f"{KEYS}{body['id']}/", bad, format="json")
            assert response.status_code == 400, bad
            assert "name" in response.json()

    def test_only_your_own_even_for_an_owner(self, alice, bob, client_for, acme):
        Membership.objects.create(user=bob, tenant=acme, role="member")
        bobs = make_key(client_for("bob", "acme"), name="Bob's")
        response = client_for("alice", "acme").patch(
            f"{KEYS}{bobs['id']}/", {"name": "Mine now"}, format="json"
        )
        assert response.status_code == 403
        assert ApiKey.all_tenants.get(pk=bobs["id"]).name == "Bob's"

    def test_not_with_a_key_and_not_put(self, alice, client_for):
        session = client_for("alice", "acme")
        body = make_key(session, read_only=False)
        url = f"{KEYS}{body['id']}/"
        assert with_key(body["key"]).patch(url, {"name": "x"}, format="json").status_code in (
            401,
            403,
        )
        assert session.put(url, {"name": "x"}, format="json").status_code == 405
