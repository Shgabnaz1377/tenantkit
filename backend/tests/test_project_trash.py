"""Deleting a project moves it to the trash; it can be restored or purged."""

from datetime import timedelta

import pytest
from django.utils import timezone

from audit.models import AuditEvent
from projects.models import Project
from projects.tasks import purge_trashed_projects
from tenancy.models import Membership

PROJECTS = "/api/projects/"


@pytest.fixture
def owner(alice, client_for):
    return client_for("alice", "acme")


def make(session, name="Apollo"):
    response = session.post(PROJECTS, {"name": name}, format="json")
    assert response.status_code == 201, response.content
    return response.json()["id"]


def actions(tenant):
    return list(
        AuditEvent.all_tenants.filter(tenant=tenant)
        .order_by("created_at", "id")
        .values_list("action", flat=True)
    )


@pytest.mark.django_db
class TestTrash:
    def test_delete_moves_to_the_trash(self, owner, acme, settings):
        settings.PROJECT_TRASH_DAYS = 30
        pk = make(owner)
        assert owner.delete(f"{PROJECTS}{pk}/").status_code == 204
        assert owner.get(PROJECTS).json()["results"] == []
        assert owner.get(f"{PROJECTS}{pk}/").status_code == 404
        trash = owner.get(f"{PROJECTS}trash/").json()["results"]
        assert [p["name"] for p in trash] == ["Apollo"]
        assert trash[0]["deleted_by"] == "alice"
        deleted = timezone.datetime.fromisoformat(trash[0]["deleted_at"])
        purge_at = timezone.datetime.fromisoformat(trash[0]["purge_at"])
        assert purge_at - deleted == timedelta(days=30)
        assert actions(acme)[-1] == "project.trashed"

    def test_restore(self, owner, acme):
        pk = make(owner)
        owner.delete(f"{PROJECTS}{pk}/")
        response = owner.post(f"{PROJECTS}{pk}/restore/")
        assert response.status_code == 200 and response.json()["deleted_at"] is None
        assert [p["id"] for p in owner.get(PROJECTS).json()["results"]] == [pk]
        assert owner.get(f"{PROJECTS}trash/").json()["results"] == []
        assert actions(acme)[-1] == "project.restored"
        # Only trashed projects can be restored or purged.
        assert owner.post(f"{PROJECTS}{pk}/restore/").status_code == 404
        assert owner.post(f"{PROJECTS}{pk}/purge/").status_code == 404

    def test_a_trashed_name_can_be_reused_but_then_not_restored(self, owner):
        pk = make(owner)
        owner.delete(f"{PROJECTS}{pk}/")
        make(owner, "apollo")  # Any case: names are unique among live projects only.
        response = owner.post(f"{PROJECTS}{pk}/restore/")
        assert response.status_code == 409 and response.json()["code"] == "name_taken"
        # Restoring under another name works; a clashing or blank one doesn't.
        assert owner.post(f"{PROJECTS}{pk}/restore/", {"name": "APOLLO"}).status_code == 409
        assert owner.post(f"{PROJECTS}{pk}/restore/", {"name": "  "}).status_code == 400
        renamed = owner.post(f"{PROJECTS}{pk}/restore/", {"name": " Apollo 1 "})
        assert renamed.status_code == 200 and renamed.json()["name"] == "Apollo 1"

    def test_the_database_refuses_live_names_differing_only_in_case(self, owner, acme):
        from django.db import IntegrityError, transaction

        from tenancy.context import tenant_context

        make(owner)
        with tenant_context(acme), pytest.raises(IntegrityError), transaction.atomic():
            Project.objects.create(name="APOLLO")

    def test_restore_respects_the_plan(self, owner, acme):
        pk = make(owner)
        owner.delete(f"{PROJECTS}{pk}/")
        acme.plan = "free"
        acme.save()
        from django.test import override_settings

        plans = {"free": {"label": "Free", "limits": {"projects": 1}}}
        with override_settings(PLANS=plans, DEFAULT_PLAN="free"):
            make(owner, "Other")  # The trashed one doesn't count.
            response = owner.post(f"{PROJECTS}{pk}/restore/")
        assert response.status_code == 403 and response.json()["code"] == "plan_limit"

    def test_purge(self, owner, acme):
        pk = make(owner)
        owner.delete(f"{PROJECTS}{pk}/")
        assert owner.post(f"{PROJECTS}{pk}/purge/").status_code == 204
        assert not Project.all_tenants.filter(pk=pk).exists()
        assert actions(acme)[-1] == "project.deleted"

    def test_who_may_delete_restore_and_purge(self, owner, alice, bob, acme, client_for):
        Membership.objects.create(user=bob, tenant=acme, role="member")
        member = client_for("bob", "acme")
        pk = make(owner)
        assert member.delete(f"{PROJECTS}{pk}/").status_code == 403
        owner.delete(f"{PROJECTS}{pk}/")
        assert [p["id"] for p in member.get(f"{PROJECTS}trash/").json()["results"]] == [pk]
        assert member.post(f"{PROJECTS}{pk}/restore/").status_code == 403
        assert member.post(f"{PROJECTS}{pk}/purge/").status_code == 403
        bobs = make(member, "Bob's")
        assert member.delete(f"{PROJECTS}{bobs}/").status_code == 204
        assert member.post(f"{PROJECTS}{bobs}/restore/").status_code == 200

    def test_trash_is_per_tenant(self, owner, bob, client_for):
        pk = make(owner)
        owner.delete(f"{PROJECTS}{pk}/")
        globex = client_for("bob", "globex")
        assert globex.get(f"{PROJECTS}trash/").json()["results"] == []
        assert globex.post(f"{PROJECTS}{pk}/restore/").status_code == 404

    def test_editing_a_trashed_project_is_refused(self, owner):
        pk = make(owner)
        owner.delete(f"{PROJECTS}{pk}/")
        response = owner.patch(f"{PROJECTS}{pk}/", {"name": "x"}, format="json")
        assert response.status_code == 404


@pytest.mark.django_db
def test_purge_task_deletes_only_old_trash(alice, acme, globex, client_for):
    acme_session = client_for("alice", "acme")
    old, recent, live = (
        make(acme_session, "Old"),
        make(acme_session, "Recent"),
        make(acme_session, "Live"),
    )
    for pk in (old, recent):
        acme_session.delete(f"{PROJECTS}{pk}/")
    Project.all_tenants.filter(pk=old).update(deleted_at=timezone.now() - timedelta(days=31))
    assert purge_trashed_projects(days=30) == {"acme": 1}
    assert set(Project.all_tenants.values_list("pk", flat=True)) == {recent, live}
    event = AuditEvent.all_tenants.filter(tenant=acme, action="project.deleted").get()
    assert event.actor is None and event.data["from_trash"] is True


@pytest.mark.django_db
def test_purge_task_goes_on_after_a_failing_tenant(
    alice, bob, acme, globex, client_for, monkeypatch
):
    for tenant, user in (("acme", "alice"), ("globex", "bob")):
        session = client_for(user, tenant)
        pk = make(session, f"Old {tenant}")
        session.delete(f"{PROJECTS}{pk}/")
    Project.all_tenants.update(deleted_at=timezone.now() - timedelta(days=31))
    from audit import log

    original = log.record

    def flaky(tenant, *args, **kwargs):
        if tenant.slug == "acme":
            raise RuntimeError("boom")
        return original(tenant, *args, **kwargs)

    monkeypatch.setattr(log, "record", flaky)
    assert purge_trashed_projects(days=30) == {"globex": 1}
    assert list(Project.all_tenants.values_list("tenant__slug", flat=True)) == ["acme"]


@pytest.mark.django_db
def test_seeding_ignores_trashed_copies(alice, acme, client_for):
    from projects.onboarding import WELCOME_PROJECT, seed_welcome_project
    from tenancy.context import tenant_context

    session = client_for("alice", "acme")
    pk = make(session, WELCOME_PROJECT)
    session.delete(f"{PROJECTS}{pk}/")
    with tenant_context(acme):
        seed_welcome_project(sender=None, tenant=acme)
        seed_welcome_project(sender=None, tenant=acme)
        assert Project.objects.filter(name=WELCOME_PROJECT, deleted_at__isnull=True).count() == 1


@pytest.mark.django_db
def test_webhook_migration_subscribes_to_trashed(acme):
    from importlib import import_module

    from django.apps import apps

    from webhooks.models import Endpoint

    hook = Endpoint.all_tenants.create(
        tenant=acme, url="https://x.example.com/", secret="s", events=["project.deleted"]
    )
    other = Endpoint.all_tenants.create(
        tenant=acme, url="https://y.example.com/", secret="s", events=["member.joined"]
    )
    migration = import_module("webhooks.migrations.0003_subscribe_project_trashed")
    migration.add_trashed(apps, None)
    hook.refresh_from_db()
    other.refresh_from_db()
    assert hook.events == ["project.deleted", "project.restored", "project.trashed"]
    assert other.events == ["member.joined"]
