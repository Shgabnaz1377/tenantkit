"""Celery tasks. Tests run with CELERY_TASK_ALWAYS_EAGER=True (config.settings_test)."""

from datetime import timedelta

import pytest
from django.conf import settings
from django.core.management import call_command
from django.utils import timezone

from audit.models import AuditEvent
from projects.models import Project
from projects.onboarding import WELCOME_PROJECT
from projects.tasks import archive_stale_projects
from tenancy.context import tenant_context
from tenancy.models import Invitation, Membership, Tenant, TenantTheme
from tenancy.tasks import onboard_tenant


def test_eager_mode_is_on():
    assert settings.CELERY_TASK_ALWAYS_EAGER is True


@pytest.mark.django_db
class TestOnboarding:
    def test_creating_a_tenant_enqueues_onboarding(
        self, alice, client_for, django_capture_on_commit_callbacks
    ):
        client = client_for("alice", "acme")
        with django_capture_on_commit_callbacks(execute=True) as callbacks:
            response = client.post(
                "/api/tenants/", {"slug": "initech", "name": "Initech"}, format="json"
            )
        assert response.status_code == 201
        assert response.json() == {
            "slug": "initech",
            "name": "Initech",
            "role": "owner",
            "onboarded": False,
            "requires_two_factor": False,
        }
        assert len(callbacks) == 1

        tenant = Tenant.objects.get(slug="initech")
        assert tenant.onboarded_at is not None
        assert TenantTheme.objects.filter(tenant=tenant).exists()
        assert Membership.objects.get(tenant=tenant).user == alice
        with tenant_context(tenant):
            assert list(Project.objects.values_list("name", flat=True)) == [WELCOME_PROJECT]

    def test_onboarding_is_idempotent(self, acme):
        first = onboard_tenant.delay(acme.pk).get()
        second = onboard_tenant.delay(acme.pk).get()
        assert first == {"tenant": "acme", "status": "onboarded"}
        assert second == {"tenant": "acme", "status": "already-onboarded"}
        assert Project.all_tenants.filter(tenant=acme).count() == 1
        assert TenantTheme.objects.filter(tenant=acme).count() == 1

    def test_onboarding_keeps_existing_theme(self, acme):
        TenantTheme.objects.create(tenant=acme, primary_color="#ABCDEF")
        onboard_tenant.delay(acme.pk)
        assert TenantTheme.objects.get(tenant=acme).primary_color == "#ABCDEF"

    def test_onboarding_seeds_only_its_tenant(self, acme, globex):
        onboard_tenant.delay(acme.pk)
        assert Project.all_tenants.filter(tenant=globex).count() == 0

    @pytest.mark.parametrize("slug", ["www", "Bad Slug", "-acme", "a" * 51])
    def test_invalid_slugs_rejected(self, alice, client_for, slug):
        response = client_for("alice", "acme").post(
            "/api/tenants/", {"slug": slug, "name": "X"}, format="json"
        )
        assert response.status_code == 400

    def test_tenant_list_is_users_memberships(self, bob, alice, client_for):
        data = client_for("bob", "globex").get("/api/tenants/").json()
        assert [t["slug"] for t in data] == ["globex"]

    def test_seed_demo_command(self, db):
        call_command("seed_demo", password="demo-pass-123")
        call_command("seed_demo", password="demo-pass-123")  # re-runnable
        slugs = {"acme", "globex", "initech"}
        assert set(Tenant.objects.values_list("slug", flat=True)) == slugs
        assert all(t.onboarded_at for t in Tenant.objects.all())
        assert Membership.objects.filter(user__username="alice").count() == 2
        # welcome project per tenant + 4 acme + 3 globex examples, none duplicated
        assert Project.all_tenants.count() == 3 + 4 + 3
        assert set(Project.all_tenants.values_list("status", flat=True)) == {
            "active",
            "done",
            "archived",
        }
        (invitation,) = Invitation.all_tenants.all()
        assert (invitation.tenant.slug, invitation.invitee.username) == ("acme", "carol")
        created = AuditEvent.all_tenants.filter(action=AuditEvent.Action.PROJECT_CREATED)
        assert created.count() == 7


@pytest.mark.django_db
class TestArchiveStaleProjects:
    def _project(self, tenant, name, status, age_days):
        with tenant_context(tenant):
            project = Project.objects.create(name=name, status=status)
        Project.all_tenants.filter(pk=project.pk).update(
            updated_at=timezone.now() - timedelta(days=age_days)
        )
        return project

    def test_archives_only_old_done_projects(self, acme, globex):
        old_done = self._project(acme, "old done", Project.Status.DONE, 40)
        new_done = self._project(acme, "new done", Project.Status.DONE, 5)
        old_active = self._project(acme, "old active", Project.Status.ACTIVE, 40)
        other = self._project(globex, "globex old done", Project.Status.DONE, 90)

        result = archive_stale_projects.delay(days=30).get()

        assert result == {"acme": 1, "globex": 1}
        statuses = dict(Project.all_tenants.values_list("pk", "status"))
        assert statuses[old_done.pk] == "archived"
        assert statuses[new_done.pk] == "done"
        assert statuses[old_active.pk] == "active"
        assert statuses[other.pk] == "archived"
        # Archiving is a change like any other: the ETag moves on.
        versions = dict(Project.all_tenants.values_list("pk", "version"))
        assert versions[old_done.pk] == 2 and versions[new_done.pk] == 1

    def test_uses_setting_by_default(self, acme, settings):
        settings.PROJECT_ARCHIVE_AFTER_DAYS = 1
        self._project(acme, "two days", Project.Status.DONE, 2)
        assert archive_stale_projects.delay().get() == {"acme": 1}

    def test_is_registered_in_beat_schedule(self):
        tasks = {entry["task"] for entry in settings.CELERY_BEAT_SCHEDULE.values()}
        assert "projects.tasks.archive_stale_projects" in tasks
