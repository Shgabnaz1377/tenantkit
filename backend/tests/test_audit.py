"""Audit log: what gets recorded, who can read it, and that it stays per tenant."""

from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from audit.models import AuditEvent
from audit.tasks import prune_audit_log
from tenancy.context import tenant_context
from tenancy.models import Membership

from .conftest import PASSWORD

URL = "/api/audit/"
Action = AuditEvent.Action


@pytest.fixture
def dave(globex):
    """In globex only, so he can sign in and accept an invitation to acme."""
    user = get_user_model().objects.create_user(username="dave", password=PASSWORD)
    Membership.objects.create(user=user, tenant=globex)
    return user


def events(tenant):
    with tenant_context(tenant):
        return list(AuditEvent.objects.order_by("id"))


@pytest.mark.django_db
class TestRecording:
    def test_member_lifecycle_is_logged(self, alice, dave, acme, client_for):
        client = client_for("alice", "acme")
        client.post("/api/invitations/", {"user": "dave", "role": "member"}, format="json")
        daves = client_for("dave", "globex")
        (offer,) = daves.get("/api/me/invitations/").json()
        daves.post(f"/api/me/invitations/{offer['id']}/accept/")
        member_id = Membership.objects.get(user=dave, tenant=acme).pk
        client.patch(f"/api/members/{member_id}/", {"role": "admin"}, format="json")
        client.delete(f"/api/members/{member_id}/")

        logged = events(acme)
        assert [e.action for e in logged] == [
            Action.MEMBER_INVITED,
            Action.MEMBER_JOINED,
            Action.MEMBER_ROLE_CHANGED,
            Action.MEMBER_REMOVED,
        ]
        assert [e.actor_username for e in logged] == ["alice", "dave", "alice", "alice"]
        assert logged[0].data == {"identifier": "dave", "role": "member"}
        assert logged[0].target_repr == ""  # never says whether an account matched
        assert all(e.target_repr == "dave" for e in logged[1:])
        assert logged[2].data == {"from": "member", "to": "admin"}

    def test_withdrawn_invitation_is_logged(self, alice, acme, client_for):
        client = client_for("alice", "acme")
        invitation_id = client.post("/api/invitations/", {"user": "x@y.io"}).json()["id"]
        client.delete(f"/api/invitations/{invitation_id}/")
        assert [e.action for e in events(acme)] == [
            Action.MEMBER_INVITED,
            Action.INVITATION_REVOKED,
        ]

    def test_leaving_is_logged_as_left(self, alice, globex, client_for):
        client = client_for("alice", "globex")
        own = Membership.objects.get(user=alice, tenant=globex)
        client.delete(f"/api/members/{own.pk}/")
        assert [e.action for e in events(globex)] == [Action.MEMBER_LEFT]

    def test_refused_changes_are_not_logged(self, alice, acme, client_for):
        own = Membership.objects.get(user=alice, tenant=acme)
        response = client_for("alice", "acme").delete(f"/api/members/{own.pk}/")
        assert response.status_code == 400  # last owner
        assert events(acme) == []

    def test_theme_update_logs_only_changed_fields(self, alice, acme, client_for):
        client = client_for("alice", "acme")
        client.patch(
            "/api/tenant/theme/",
            {"primary_color": "#E11D48", "text_color": "#111827"},  # text colour unchanged
            format="json",
        )
        (event,) = events(acme)
        assert event.action == Action.THEME_UPDATED
        assert event.data == {"primary_color": {"from": "#4F46E5", "to": "#E11D48"}}

    def test_theme_save_without_changes_is_not_logged(self, alice, acme, client_for):
        client_for("alice", "acme").patch(
            "/api/tenant/theme/", {"primary_color": "#4F46E5"}, format="json"
        )
        assert events(acme) == []

    def test_project_create_and_delete(self, alice, acme, client_for):
        client = client_for("alice", "acme")
        project_id = client.post("/api/projects/", {"name": "Roadmap"}, format="json").json()["id"]
        client.delete(f"/api/projects/{project_id}/")
        client.post(f"/api/projects/{project_id}/purge/")
        created, trashed, deleted = events(acme)
        assert (created.action, created.target_id) == (Action.PROJECT_CREATED, str(project_id))
        assert trashed.action == Action.PROJECT_TRASHED
        assert deleted.action == Action.PROJECT_DELETED
        assert deleted.data == {"name": "Roadmap", "status": "active"}

    def test_actor_name_survives_user_deletion(self, alice, dave, acme, client_for):
        client_for("alice", "acme").post("/api/invitations/", {"user": "dave"}, format="json")
        alice.delete()
        # Deleting the account also withdraws (and logs) the invitation it sent.
        (event,) = [e for e in events(acme) if e.action == "member.invited"]
        assert event.actor is None
        assert event.actor_username == "alice"


@pytest.mark.django_db
class TestReading:
    def test_admin_reads_own_tenant_newest_first(self, alice, bob, acme, globex, client_for):
        client_for("alice", "acme").post("/api/projects/", {"name": "A1"}, format="json")
        client_for("alice", "acme").post("/api/projects/", {"name": "A2"}, format="json")
        client_for("bob", "globex").post("/api/projects/", {"name": "G1"}, format="json")

        data = client_for("alice", "acme").get(URL).json()
        assert [e["target_repr"] for e in data["results"]] == ["A2", "A1"]
        assert data["results"][0]["action_label"] == "Project created"
        assert data["results"][0]["actor"] == "alice"

    def test_filter_by_action(self, alice, dave, acme, client_for):
        client = client_for("alice", "acme")
        client.post("/api/projects/", {"name": "A1"}, format="json")
        client.post("/api/invitations/", {"user": "dave"}, format="json")
        data = client.get(f"{URL}?action=member.invited").json()
        assert [e["action"] for e in data["results"]] == ["member.invited"]

    def test_plain_member_cannot_read(self, alice, client_for):
        assert client_for("alice", "globex").get(URL).status_code == 403

    def test_log_is_read_only(self, alice, client_for):
        client = client_for("alice", "acme")
        assert client.post(URL, {"action": "theme.updated"}, format="json").status_code == 405


@pytest.mark.django_db
class TestRetention:
    def test_prunes_only_old_events_in_every_tenant(self, alice, acme, globex, client_for):
        client_for("alice", "acme").post("/api/projects/", {"name": "old"}, format="json")
        client_for("alice", "globex").post("/api/projects/", {"name": "old"}, format="json")
        client_for("alice", "acme").post("/api/projects/", {"name": "new"}, format="json")
        long_ago = timezone.now() - timedelta(days=400)
        AuditEvent.all_tenants.filter(target_repr="old").update(created_at=long_ago)

        assert prune_audit_log.delay().get() == 2
        assert list(AuditEvent.all_tenants.values_list("target_repr", flat=True)) == ["new"]


@pytest.mark.django_db
class TestAuditAdmin:
    @pytest.fixture
    def operator(self, client):
        user = get_user_model().objects.create_superuser("ops", "ops@example.com", PASSWORD)
        client.force_login(user)
        return client

    def test_superuser_can_delete_a_tenant_with_history(self, operator, acme, alice):
        from tenancy.models import Tenant

        AuditEvent.all_tenants.create(tenant=acme, action=Action.THEME_UPDATED)
        url = f"/admin/tenancy/tenant/{acme.pk}/delete/"
        page = operator.get(url)
        assert page.status_code == 200
        operator.post(url, {"post": "yes"})
        assert not Tenant.objects.filter(pk=acme.pk).exists()
        assert not AuditEvent.all_tenants.filter(tenant_id=acme.pk).exists()

    def test_single_events_cannot_be_deleted_or_bulk_deleted(self, operator, acme):
        event = AuditEvent.all_tenants.create(tenant=acme, action=Action.THEME_UPDATED)
        assert operator.get(f"/admin/audit/auditevent/{event.pk}/delete/").status_code == 403
        changelist = operator.get("/admin/audit/auditevent/")
        assert changelist.status_code == 200
        assert b"delete_selected" not in changelist.content
        assert AuditEvent.all_tenants.filter(pk=event.pk).exists()
