"""Fixes from the 63rd bug-hunt pass (backend)."""

import importlib
from datetime import timedelta

import pytest
from django.apps import apps
from django.utils import timezone

from notifications.models import Notification
from projects.models import Comment
from tenancy import invite_links, lifecycle
from tenancy.models import Membership, Tenant
from webhooks.models import Delivery, Endpoint
from webhooks.serializers import EndpointSerializer

from .conftest import _user
from .test_mentions import PROJECTS, commit, say  # noqa: F401  (commit is a fixture)
from .test_webhooks import HOOKS, add

pytestmark = pytest.mark.django_db


@pytest.fixture
def owner(alice, client_for):
    return client_for("alice", "acme")


def test_an_edit_of_a_comment_deleted_meanwhile_is_a_404(
    owner,
    monkeypatch,
    commit,  # noqa: F811
):
    from projects.serializers import CommentSerializer

    project = owner.post(PROJECTS, {"name": "Apollo"}, format="json").json()["id"]
    comment = say(owner, project, "First", commit)
    real = CommentSerializer.validate

    def deleted_meanwhile(self, attrs):
        Comment.all_tenants.filter(pk=comment["id"]).delete()
        return real(self, attrs)

    monkeypatch.setattr(CommentSerializer, "validate", deleted_meanwhile)
    response = owner.patch(
        f"{PROJECTS}{project}/comments/{comment['id']}/", {"body": "Edited"}, format="json"
    )
    assert response.status_code == 404


def test_an_edit_of_a_webhook_deleted_meanwhile_is_a_404(owner, monkeypatch):
    hook = add(owner)
    real = EndpointSerializer.validate

    def deleted_meanwhile(self, attrs):
        Endpoint.all_tenants.filter(pk=hook["id"]).delete()
        return real(self, attrs)

    monkeypatch.setattr(EndpointSerializer, "validate", deleted_meanwhile)
    response = owner.patch(f"{HOOKS}{hook['id']}/", {"description": "CI"}, format="json")
    assert response.status_code == 404


def test_turning_a_webhook_on_doesnt_send_what_was_queued_while_off(owner):
    hook = add(owner)
    owner.patch(f"{HOOKS}{hook['id']}/", {"is_active": False}, format="json")
    endpoint = Endpoint.all_tenants.get(pk=hook["id"])
    # An event queued just as it was turned off, after its pending ones were failed.
    late = Delivery.all_tenants.create(
        tenant_id=endpoint.tenant_id,
        endpoint=endpoint,
        event_type="project.created",
        payload={},
        next_attempt_at=timezone.now(),
    )
    owner.patch(f"{HOOKS}{hook['id']}/", {"is_active": True}, format="json")
    late.refresh_from_db()
    assert late.status == Delivery.Status.FAILED


def test_existing_comments_keep_their_count_of_people_told(alice, acme):
    dave = _user("dave", a=(acme, Membership.Role.MEMBER))
    from projects.models import Project
    from tenancy.context import tenant_context

    with tenant_context(acme):
        project = Project.objects.create(name="Apollo", owner=alice)
        comment = Comment.objects.create(
            project=project, author=alice, author_username="alice", body="@dave"
        )
    Notification.objects.create(user=dave, kind="mention", tenant=acme, comment=comment)
    migration = importlib.import_module("projects.migrations.0008_backfill_mentions_sent")
    migration.backfill(apps, None)
    assert Comment.all_tenants.get(pk=comment.pk).mentions_sent == 1


def test_one_tenant_that_wont_purge_doesnt_keep_the_others(acme, globex, monkeypatch):
    long_ago = timezone.now() - timedelta(days=400)
    Tenant.objects.filter(pk__in=[acme.pk, globex.pk]).update(is_active=False, closed_at=long_ago)
    real = lifecycle._purge

    def acme_fails(tenant, cutoff):
        if tenant.pk == acme.pk:
            raise RuntimeError("lock timeout")
        return real(tenant, cutoff)

    monkeypatch.setattr(lifecycle, "_purge", acme_fails)
    assert lifecycle.purge_closed_tenants() == 1
    assert not Tenant.objects.filter(pk=globex.pk).exists()


def test_joining_by_link_while_joining_another_way_is_not_a_server_error(owner, monkeypatch):
    from tenancy import plans

    from .test_invite_links import make_link, token_of

    erin = _user("erin")
    token = token_of(make_link(owner))
    real = plans.enforce

    def joined_meanwhile(tenant, *args, **kwargs):
        real(tenant, *args, **kwargs)
        # An invitation accepted in another tab lands just before this insert.
        Membership.objects.create(user=erin, tenant=tenant, role=Membership.Role.MEMBER)

    monkeypatch.setattr(plans, "enforce", joined_meanwhile)
    membership, created = invite_links.join(erin, token)
    assert created is False
    assert membership.user == erin
