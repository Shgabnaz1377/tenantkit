"""Fixes from the 61st bug-hunt pass (backend)."""

import pytest
from django.contrib.auth import get_user_model

from notifications.models import Notification
from projects.mentions import MAX_MENTIONS
from tenancy.models import Invitation, Membership, Tenant

from .conftest import _user
from .test_due_dates import make
from .test_mentions import PROJECTS, commit, say  # noqa: F401  (commit is a fixture)

pytestmark = pytest.mark.django_db
INVITATIONS = "/api/invitations/"


def test_edits_cant_mail_more_people_than_one_comment_may(
    alice,
    acme,
    client_for,
    commit,  # noqa: F811
):
    owner = client_for("alice", "acme")
    project = owner.post(PROJECTS, {"name": "Apollo"}, format="json").json()["id"]
    people = [_user(f"m{i}", a=(acme, Membership.Role.MEMBER)) for i in range(2 * MAX_MENTIONS)]
    first = " ".join(f"@{u.username}" for u in people[:MAX_MENTIONS])
    comment = say(owner, project, first, commit)
    everyone = " ".join(f"@{u.username}" for u in people)
    with commit():
        owner.patch(
            f"{PROJECTS}{project}/comments/{comment['id']}/", {"body": everyone}, format="json"
        )
    assert Notification.objects.filter(kind="mention").count() == MAX_MENTIONS


def test_typing_the_exact_other_look_alike_name_invites_that_account(alice, acme, client_for):
    _user("Max")
    lower = get_user_model().objects.create_user(username="max", email="m2@example.com")
    owner = client_for("alice", "acme")
    owner.post(INVITATIONS, {"user": "Max", "role": "member"}, format="json")
    typed = owner.post(INVITATIONS, {"user": "max", "role": "member"}, format="json")
    assert typed.status_code == 201, typed.content
    assert Invitation.all_tenants.get().invitee == lower


def test_the_account_download_leaves_out_a_closed_tenant(alice, acme, client_for):
    make(client_for("alice", "acme"), "Apollo")
    globex = client_for("alice", "globex")
    Tenant.objects.filter(pk=acme.pk).update(is_active=False)
    export = globex.get("/api/auth/account/export/").json()
    assert "Apollo" not in str(export)
