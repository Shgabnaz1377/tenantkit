"""Fixes from the 67th bug-hunt pass (backend)."""

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from audit.models import AuditEvent
from projects.models import Project
from tenancy.context import tenant_context
from tenancy.models import Invitation, Membership
from webhooks.models import Endpoint
from webhooks.views import EndpointViewSet

from .conftest import _user
from .test_invitations import dave, invite  # noqa: F401 (fixture)
from .test_webhooks import HOOKS, add

PROJECTS = "/api/projects/"
TRASH = f"{PROJECTS}trash/"

pytestmark = pytest.mark.django_db


@pytest.fixture
def owner(alice, client_for):
    return client_for("alice", "acme")


def test_one_bulk_trash_pages_without_skipping_when_one_is_restored(alice, acme, owner):
    now = timezone.now()
    with tenant_context(acme):
        ids = [
            Project.objects.create(name=f"P{i}", owner=alice, deleted_at=now).pk for i in range(5)
        ]
    first = owner.get(TRASH, {"page_size": 2}).json()
    seen = [p["id"] for p in first["results"]]
    assert seen == sorted(ids, reverse=True)[:2]
    with tenant_context(acme):  # One of the first page is restored meanwhile.
        Project.objects.filter(pk=seen[0]).update(deleted_at=None)
    while first["next"]:
        first = owner.get(first["next"]).json()
        seen += [p["id"] for p in first["results"]]
    assert sorted(seen) == sorted(ids)  # None skipped, none twice.


def test_the_trash_ignores_ordering_and_refuses_a_bad_cursor(alice, acme, owner):
    with tenant_context(acme):
        for i in range(3):
            Project.objects.create(name=f"P{i}", owner=alice, deleted_at=timezone.now())
    page = owner.get(TRASH, {"page_size": 2, "ordering": "due_on"})
    assert page.status_code == 200
    assert owner.get(page.json()["next"]).status_code == 200
    assert owner.get(TRASH, {"cursor": "nonsense!"}).status_code == 404


def test_the_owner_filter_keeps_look_alikes_apart_beside_other_filters(alice, acme, owner):
    upper = _user("Max", a=(acme, Membership.Role.MEMBER))
    lower = get_user_model().objects.create_user(username="max", email="m2@example.com")
    Membership.objects.create(user=lower, tenant=acme, role=Membership.Role.MEMBER)
    with tenant_context(acme):
        Project.objects.create(name="Uppers", owner=upper)
        Project.objects.create(name="Lowers", owner=lower, status=Project.Status.ARCHIVED)
    response = owner.get(PROJECTS, {"owner": "max", "status": "active"})
    assert [p["name"] for p in response.json()["results"]] == []


def test_withdrawing_an_invitation_accepted_meanwhile_logs_nothing(alice, dave, acme, owner):  # noqa: F811
    invite(owner, "dave")
    invitation = Invitation.all_tenants.get(tenant=acme, invitee=dave)
    Invitation.all_tenants.filter(pk=invitation.pk).delete()  # Accepted just now.
    from tenancy import members

    with tenant_context(acme), pytest.raises(Exception) as raised:
        members.revoke(Membership.objects.get(user=alice, tenant=acme), invitation)
    assert getattr(raised.value, "status_code", None) == 404
    assert not AuditEvent.all_tenants.filter(action="invitation.revoked").exists()


def test_deleting_a_webhook_twice_at_once_logs_it_once(owner, monkeypatch):
    hook = add(owner)
    real = EndpointViewSet.get_object

    def deleted_meanwhile(self):
        endpoint = real(self)
        Endpoint.all_tenants.filter(pk=endpoint.pk).delete()
        return endpoint

    monkeypatch.setattr(EndpointViewSet, "get_object", deleted_meanwhile)
    assert owner.delete(f"{HOOKS}{hook['id']}/").status_code == 404
    assert not AuditEvent.all_tenants.filter(action="webhook.deleted").exists()
