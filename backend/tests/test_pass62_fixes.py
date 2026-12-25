"""Fixes from the 62nd bug-hunt pass (backend)."""

from datetime import timedelta

import pytest
from django.utils import timezone

from notifications.models import Notification
from projects.mentions import MAX_MENTIONS
from projects.models import Comment
from tenancy import lifecycle
from tenancy.models import Membership, Tenant

from .conftest import _user
from .test_mentions import PROJECTS, commit, say  # noqa: F401  (commit is a fixture)

pytestmark = pytest.mark.django_db


def test_edits_naming_new_people_each_time_stop_at_the_cap(
    alice,
    acme,
    client_for,
    commit,  # noqa: F811
):
    owner = client_for("alice", "acme")
    project = owner.post(PROJECTS, {"name": "Apollo"}, format="json").json()["id"]
    groups = [
        [_user(f"g{g}m{i}", a=(acme, Membership.Role.MEMBER)) for i in range(MAX_MENTIONS)]
        for g in range(3)
    ]
    names = [" ".join(f"@{u.username}" for u in group) for group in groups]
    comment = say(owner, project, names[0], commit)
    for body in names[1:]:  # Each edit names only new people.
        with commit():
            owner.patch(
                f"{PROJECTS}{project}/comments/{comment['id']}/", {"body": body}, format="json"
            )
    told = set(Notification.objects.filter(kind="mention").values_list("user_id", flat=True))
    ever = Comment.all_tenants.get(pk=comment["id"]).mentions_sent
    assert ever == MAX_MENTIONS
    assert not told & {u.pk for u in groups[2]}


def test_the_purge_spares_a_tenant_reopened_after_it_was_listed(acme, monkeypatch):
    long_ago = timezone.now() - timedelta(days=400)
    Tenant.objects.filter(pk=acme.pk).update(is_active=False, closed_at=long_ago)
    real = lifecycle._closed_before

    def then_reopened(cutoff):
        listed = real(cutoff)
        # An operator reopens it just after the purge read its list.
        Tenant.objects.filter(pk=acme.pk).update(is_active=True, closed_at=None)
        return listed

    monkeypatch.setattr(lifecycle, "_closed_before", then_reopened)
    assert lifecycle.purge_closed_tenants() == 0
    assert Tenant.objects.filter(pk=acme.pk, is_active=True).exists()
