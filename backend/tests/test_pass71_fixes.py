"""Fixes from the 71st bug-hunt pass (backend)."""

import threading

import pytest
from django.db import connection, transaction

from apikeys.views import ApiKeyViewSet
from audit.log import Action, record
from audit.models import AuditEvent
from notifications.models import Notification
from projects.models import Project
from projects.views import CommentViewSet, lock_tenant
from tenancy.models import Membership

from .conftest import _user
from .test_api_keys import KEYS
from .test_mentions import PROJECTS, commit, say  # noqa: F401  (commit is a fixture)


@pytest.fixture
def owner(alice, client_for):
    return client_for("alice", "acme")


@pytest.mark.django_db(transaction=True)
@pytest.mark.skipif(connection.vendor != "postgresql", reason="SQLite has no row locks")
def test_a_held_tenant_lock_doesnt_hold_up_the_audit_log(alice, acme):
    logged = threading.Event()

    def log():
        try:
            with transaction.atomic():
                record(acme, Action.PROJECT_UPDATED, actor=alice)
            logged.set()
        finally:
            connection.close()

    with transaction.atomic():
        lock_tenant(acme)  # A rename, say, holding the tenant.
        thread = threading.Thread(target=log)
        thread.start()
        # The insert's foreign key check must not wait for this lock: a write
        # that locked a project and then logged would otherwise deadlock.
        assert logged.wait(timeout=5)
    thread.join(timeout=5)
    assert AuditEvent.all_tenants.filter(action=Action.PROJECT_UPDATED).exists()


@pytest.mark.django_db
def test_a_key_made_by_someone_removed_meanwhile_is_refused(acme, client_for, monkeypatch):
    _user("bob", a=(acme, Membership.Role.MEMBER))
    bob = client_for("bob", "acme")
    real = ApiKeyViewSet.create

    def removed_meanwhile(self, request, *args, **kwargs):
        Membership.objects.filter(user__username="bob", tenant=acme).delete()
        return real(self, request, *args, **kwargs)

    monkeypatch.setattr(ApiKeyViewSet, "create", removed_meanwhile)
    response = bob.post(KEYS, {"name": "CI"}, format="json")
    assert response.status_code == 403


@pytest.mark.django_db
def test_an_edit_on_a_project_trashed_meanwhile_is_a_404(
    acme,
    owner,
    monkeypatch,
    commit,  # noqa: F811
):
    _user("carol", a=(acme, Membership.Role.MEMBER))
    project = owner.post(PROJECTS, {"name": "Apollo"}, format="json").json()["id"]
    comment = say(owner, project, "Hello", commit)
    real = CommentViewSet.get_object

    def trashed_meanwhile(self):
        found = real(self)
        Project.all_tenants.filter(pk=project).update(deleted_at="2026-01-01T00:00Z")
        return found

    monkeypatch.setattr(CommentViewSet, "get_object", trashed_meanwhile)
    response = owner.patch(
        f"{PROJECTS}{project}/comments/{comment['id']}/", {"body": "Hi @carol"}, format="json"
    )
    assert response.status_code == 404
    assert not Notification.objects.filter(kind="mention").exists()
