"""Fixes from the 60th bug-hunt pass (backend), as revised in the 61st."""

import pytest
from django.contrib.auth import get_user_model

from notifications.models import Notification
from projects.mentions import MAX_MENTIONS
from tenancy.models import Invitation, Membership

from .conftest import _user
from .test_mentions import PROJECTS, commit, say  # noqa: F401  (commit is a fixture)

pytestmark = pytest.mark.django_db
INVITATIONS = "/api/invitations/"


def test_an_edit_that_drops_a_name_has_room_for_the_one_it_adds(
    alice,
    acme,
    client_for,
    commit,  # noqa: F811
):
    owner = client_for("alice", "acme")
    project = owner.post(PROJECTS, {"name": "Apollo"}, format="json").json()["id"]
    named = [_user(f"m{i}", a=(acme, Membership.Role.MEMBER)) for i in range(MAX_MENTIONS)]
    zoe = _user("zoe", a=(acme, Membership.Role.MEMBER))  # The highest id.
    comment = say(owner, project, " ".join(f"@{u.username}" for u in named), commit)
    kept = " ".join(f"@{u.username}" for u in named[1:])
    with commit():
        response = owner.patch(
            f"{PROJECTS}{project}/comments/{comment['id']}/",
            {"body": f"{kept} @zoe"},
            format="json",
        )
    assert response.status_code == 200, response.content
    assert Notification.objects.filter(kind="mention", user=zoe).exists()
    assert not Notification.objects.filter(kind="mention", user=named[0]).exists()


def test_sending_again_reaches_the_account_it_found_first(alice, acme, client_for):
    # From before sign-up refused names that differ only in case.
    upper = _user("Max")
    get_user_model().objects.create_user(username="max", email="m2@example.com")
    owner = client_for("alice", "acme")
    sent = owner.post(INVITATIONS, {"user": "Max", "role": "member"}, format="json")
    assert sent.status_code == 201, sent.content
    identifier = sent.json()["identifier"]
    assert identifier == "max"
    # "Send again" posts the identifier as stored, saying it is a resend.
    again = owner.post(
        INVITATIONS, {"user": identifier, "role": "member", "resend": True}, format="json"
    )
    assert again.status_code == 201, again.content
    assert Invitation.all_tenants.get().invitee == upper
