"""Tenant and account data export."""

import pytest

from audit.log import Action, record
from audit.models import AuditEvent
from projects.models import Project
from tenancy.context import tenant_context
from tenancy.models import Invitation, Membership

TENANT_EXPORT = "/api/tenant/export/"
ACCOUNT_EXPORT = "/api/auth/account/export/"


@pytest.fixture
def data(alice, bob, acme, globex):
    """alice owns acme and is a member of globex; bob owns globex."""
    with tenant_context(acme):
        Project.objects.create(name="Acme roadmap", owner=alice)
        Invitation.objects.create(identifier="dave@example.com", invited_by=alice)
    with tenant_context(globex):
        Project.objects.create(name="Globex secret", owner=bob)
        Project.objects.create(name="Alice in globex", owner=alice)
    record(acme, Action.PROJECT_CREATED, actor=alice, data={"name": "Acme roadmap"})
    record(globex, Action.PROJECT_CREATED, actor=bob, data={"name": "Globex secret"})


@pytest.mark.django_db
class TestTenantExport:
    def test_owner_downloads_everything_in_the_tenant_and_nothing_else(
        self, data, client_for, acme
    ):
        response = client_for("alice", "acme").get(TENANT_EXPORT)
        assert response.status_code == 200
        assert response["Content-Disposition"].startswith('attachment; filename="acme-export-')
        assert response["Cache-Control"] == "no-store"
        doc = response.json()
        assert doc["format"] == "tenantkit.tenant-export"
        assert doc["version"] == 1
        assert doc["tenant"]["slug"] == "acme"
        assert [m["username"] for m in doc["members"]] == ["alice"]
        assert [p["name"] for p in doc["projects"]] == ["Acme roadmap"]
        assert [i["identifier"] for i in doc["invitations"]] == ["dave@example.com"]
        assert {e["data"].get("name") for e in doc["audit_log"]} == {"Acme roadmap"}
        assert "Globex" not in response.content.decode()

    def test_does_not_reveal_who_declined(self, data, client_for, acme):
        from django.utils import timezone

        with tenant_context(acme):
            Invitation.objects.update(declined_at=timezone.now())
        doc = client_for("alice", "acme").get(TENANT_EXPORT).json()
        assert all("declined_at" not in i for i in doc["invitations"])

    def test_is_recorded_after_building(self, data, client_for, acme):
        doc = client_for("alice", "acme").get(TENANT_EXPORT).json()
        assert "tenant.exported" not in [e["action"] for e in doc["audit_log"]]
        assert AuditEvent.all_tenants.filter(tenant=acme, action="tenant.exported").exists()

    @pytest.mark.parametrize("role", ["admin", "member"])
    def test_only_owners(self, data, client_for, acme, alice, role):
        Membership.objects.filter(user=alice, tenant=acme).update(role=role)
        assert client_for("alice", "acme").get(TENANT_EXPORT).status_code == 403

    def test_is_rate_limited(self, data, client_for, monkeypatch):
        from rest_framework.throttling import SimpleRateThrottle

        monkeypatch.setattr(
            SimpleRateThrottle,
            "THROTTLE_RATES",
            {**SimpleRateThrottle.THROTTLE_RATES, "export": "1/hour"},
        )
        session = client_for("alice", "acme")
        assert session.get(TENANT_EXPORT).status_code == 200
        assert session.get(TENANT_EXPORT).status_code == 429


@pytest.mark.django_db
class TestAccountExport:
    def test_collects_the_user_across_tenants(self, data, client_for):
        response = client_for("alice", "acme").get(ACCOUNT_EXPORT)
        assert response.status_code == 200
        assert response["Content-Disposition"].startswith('attachment; filename="alice-data-')
        doc = response.json()
        assert doc["format"] == "tenantkit.account-export"
        assert doc["user"]["username"] == "alice"
        assert [(m["tenant"], m["role"]) for m in doc["memberships"]] == [
            ("acme", "owner"),
            ("globex", "member"),
        ]
        assert sorted(p["name"] for p in doc["projects_owned"]) == [
            "Acme roadmap",
            "Alice in globex",
        ]
        assert [i["identifier"] for i in doc["invitations_sent"]] == ["dave@example.com"]
        assert [(e["tenant"], e["action"]) for e in doc["activity"]] == [
            ("acme", "project.created")
        ]
        assert doc["email_verification"]["current_email_verified"] is False
        assert [d["device"] for d in doc["known_devices"]] == ["an unknown device"]
        # Other people's things stay out.
        assert "Globex secret" not in response.content.decode()

    def test_leaves_out_tenants_the_user_left(self, data, alice, globex, client_for):
        record(globex, Action.MEMBER_INVITED, actor=alice, data={"identifier": "x"})
        Membership.objects.filter(user=alice, tenant=globex).delete()
        doc = client_for("alice", "acme").get(ACCOUNT_EXPORT).json()
        assert [p["name"] for p in doc["projects_owned"]] == ["Acme roadmap"]
        assert {e["tenant"] for e in doc["activity"]} == {"acme"}
        assert "globex" not in str(doc)

    def test_works_without_a_tenant(self, db, api, login):
        from django.contrib.auth import get_user_model

        from .conftest import PASSWORD

        get_user_model().objects.create_user("nina", "nina@example.com", PASSWORD)
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {login('nina')['access']}")
        doc = api.get(ACCOUNT_EXPORT).json()
        assert doc["memberships"] == [] and doc["projects_owned"] == []

    def test_needs_a_session(self, api):
        assert api.get(ACCOUNT_EXPORT).status_code == 401
