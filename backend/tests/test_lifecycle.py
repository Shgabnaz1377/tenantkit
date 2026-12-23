"""Closing tenants, purging them, and deleting accounts."""

from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from audit.models import AuditEvent
from projects.models import Project
from tenancy.context import tenant_context
from tenancy.lifecycle import purge_closed_tenants
from tenancy.models import Invitation, Membership, Tenant

from .conftest import PASSWORD

CLOSE = "/api/tenant/close/"
DELETE_ACCOUNT = "/api/auth/account/delete/"
REFRESH = "/api/auth/refresh/"


def close(client, slug="acme", password=PASSWORD):
    return client.post(CLOSE, {"slug": slug, "password": password}, format="json")


@pytest.mark.django_db
class TestClosingATenant:
    def test_owner_closes_it_and_every_member_loses_access_at_once(
        self, alice, bob, acme, globex, client_for, login, api
    ):
        Membership.objects.create(user=bob, tenant=acme, role="member")
        bobs = client_for("bob", "acme")
        assert close(client_for("alice", "acme")).status_code == 204

        acme.refresh_from_db()
        assert not acme.is_active and acme.closed_at is not None
        assert bobs.get("/api/projects/").status_code in (401, 404)
        assert "acme" not in [t["slug"] for t in login("bob")["tenants"]]
        # The other tenant is untouched.
        assert client_for("alice", "globex").get("/api/projects/").status_code == 200

    def test_only_owners(self, alice, acme, client_for):
        Membership.objects.filter(user=alice, tenant=acme).update(role="admin")
        assert close(client_for("alice", "acme")).status_code == 403

    def test_needs_the_slug_typed_again(self, alice, client_for):
        response = close(client_for("alice", "acme"), slug="acm")
        assert response.status_code == 400
        assert "slug" in response.json()

    def test_needs_the_password(self, alice, acme, client_for):
        assert close(client_for("alice", "acme"), password="wrong").status_code == 400
        acme.refresh_from_db()
        assert acme.is_active

    def test_is_recorded(self, alice, acme, client_for):
        close(client_for("alice", "acme"))
        assert AuditEvent.all_tenants.filter(tenant=acme, action="tenant.closed").exists()


@pytest.mark.django_db
class TestPurging:
    def test_deletes_closed_tenants_after_the_grace_period_only(self, alice, acme, globex):
        with tenant_context(acme):
            Project.objects.create(name="Secret")
        Tenant.objects.filter(pk=acme.pk).update(
            is_active=False, closed_at=timezone.now() - timedelta(days=31)
        )
        Tenant.objects.filter(pk=globex.pk).update(
            is_active=False, closed_at=timezone.now() - timedelta(days=5)
        )
        assert purge_closed_tenants() == 1
        assert not Tenant.objects.filter(pk=acme.pk).exists()
        assert not Project.all_tenants.filter(tenant_id=acme.pk).exists()
        assert not Membership.objects.filter(tenant_id=acme.pk).exists()
        assert Tenant.objects.filter(pk=globex.pk).exists()  # Still in its grace period.

    def test_never_touches_open_tenants(self, acme):
        Tenant.objects.filter(pk=acme.pk).update(closed_at=timezone.now() - timedelta(days=99))
        assert purge_closed_tenants() == 0

    def test_reopening_cancels_the_purge(self, acme):
        Tenant.objects.filter(pk=acme.pk).update(
            is_active=False, closed_at=timezone.now() - timedelta(days=99)
        )
        acme.refresh_from_db()
        acme.is_active = True
        acme.save(update_fields=["is_active"])
        acme.refresh_from_db()
        assert acme.closed_at is None
        Tenant.objects.filter(pk=acme.pk).update(is_active=False)  # Suspended, not closed.
        assert purge_closed_tenants() == 0

    def test_task_runs(self, db):
        from tenancy.tasks import purge_closed_tenants as task

        assert task.delay().get() == 0


@pytest.mark.django_db
class TestDeletingAnAccount:
    def delete(self, client, password=PASSWORD):
        return client.post(DELETE_ACCOUNT, {"password": password}, format="json")

    def test_deletes_the_user_and_closes_tenants_they_were_alone_in(
        self, alice, bob, acme, globex, client_for, api
    ):
        # alice: owner of acme (alone), member of globex (with bob).
        session = client_for("alice", "acme")
        response = self.delete(session)
        assert response.status_code == 200
        assert response.json() == {"closed_tenants": ["acme"]}
        assert not get_user_model().objects.filter(username="alice").exists()
        acme.refresh_from_db()
        globex.refresh_from_db()
        assert not acme.is_active
        assert globex.is_active
        left = AuditEvent.all_tenants.get(tenant=globex, action="member.left")
        assert left.actor_username == "alice"
        assert left.data["account_deleted"] is True

    def test_sole_owner_of_a_tenant_with_others_must_hand_over_first(
        self, alice, bob, acme, client_for
    ):
        Membership.objects.create(user=bob, tenant=acme, role="admin")
        response = self.delete(client_for("alice", "acme"))
        assert response.status_code == 400
        assert response.json()["code"] == "sole_owner"
        assert "Acme" in response.json()["detail"]
        assert get_user_model().objects.filter(username="alice").exists()

        Membership.objects.filter(user=bob, tenant=acme).update(role="owner")
        assert self.delete(client_for("alice", "acme")).status_code == 200
        acme.refresh_from_db()
        assert acme.is_active  # bob still runs it.

    def test_needs_the_password(self, alice, client_for):
        assert self.delete(client_for("alice", "acme"), password="nope").status_code == 400
        assert get_user_model().objects.filter(username="alice").exists()

    def test_their_rows_in_other_tenants_are_kept_without_them(
        self, alice, bob, acme, globex, client_for
    ):
        # Runs from an acme-scoped request, yet must update rows in globex too.
        with tenant_context(globex):
            project = Project.objects.create(name="Shared", owner=alice)
        assert self.delete(client_for("alice", "acme")).status_code == 200
        project = Project.all_tenants.get(pk=project.pk)
        assert project.owner is None

    def test_withdraws_the_invitations_they_sent(self, alice, bob, globex, client_for):
        with tenant_context(globex):
            Invitation.objects.create(identifier="dave@example.com", invited_by=alice)
            Invitation.objects.create(identifier="erin", invited_by=bob)
        assert self.delete(client_for("alice", "acme")).status_code == 200
        assert list(Invitation.all_tenants.values_list("identifier", flat=True)) == ["erin"]
        event = AuditEvent.all_tenants.get(tenant=globex, action="invitation.revoked")
        assert event.data["identifier"] == "dave@example.com"
        assert event.data["account_deleted"] is True

    def test_closes_a_suspended_tenant_they_were_alone_in(self, alice, acme):
        from tenancy.lifecycle import delete_account

        Tenant.objects.filter(pk=acme.pk).update(is_active=False)  # Suspended by an operator.
        assert "acme" in delete_account(alice)
        acme.refresh_from_db()
        assert acme.closed_at is not None

    def test_sole_owner_of_a_suspended_tenant_with_others_is_blocked(self, alice, bob, acme):
        from rest_framework.exceptions import ValidationError

        from tenancy.lifecycle import delete_account

        Membership.objects.create(user=bob, tenant=acme, role="member")
        Tenant.objects.filter(pk=acme.pk).update(is_active=False)
        with pytest.raises(ValidationError):
            delete_account(alice)

    def test_does_not_restart_the_grace_period_of_a_closed_tenant(self, alice, acme):
        from tenancy.lifecycle import delete_account

        closed_at = timezone.now() - timedelta(days=20)
        Tenant.objects.filter(pk=acme.pk).update(is_active=False, closed_at=closed_at)
        assert "acme" not in delete_account(alice)
        acme.refresh_from_db()
        assert acme.closed_at == closed_at

    def test_works_without_a_tenant(self, db, api, login):
        get_user_model().objects.create_user("nina", "nina@example.com", PASSWORD)
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {login('nina')['access']}")
        response = self.delete(api)
        assert response.json() == {"closed_tenants": []}
