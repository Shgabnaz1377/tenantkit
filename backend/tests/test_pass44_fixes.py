"""Fixes from the 44th bug-hunt pass (backend)."""

import pytest
from django.contrib.auth import get_user_model

from projects.mentions import mentioned_user_ids
from tenancy import plans
from tenancy.models import Invitation, Membership

from .conftest import _user

pytestmark = pytest.mark.django_db
INVITATIONS = "/api/invitations/"


@pytest.fixture
def look_alikes(acme):
    # From before sign-up refused names that differ only in case.
    upper = _user("Max", a=(acme, Membership.Role.MEMBER))
    lower = get_user_model().objects.create_user(username="max", email="m2@example.com")
    Membership.objects.create(user=lower, tenant=acme, role=Membership.Role.MEMBER)
    return upper, lower


def test_a_mention_of_one_look_alike_name_names_only_that_one(acme, look_alikes):
    upper, lower = look_alikes
    assert mentioned_user_ids(acme, "@max look") == {lower.pk}
    assert mentioned_user_ids(acme, "@Max look") == {upper.pk}
    assert mentioned_user_ids(acme, "@MAX look") == set()  # Never a guess.


def test_a_mention_still_ignores_case_when_only_one_member_matches(acme, alice):
    assert mentioned_user_ids(acme, "thanks @ALICE.") == {alice.pk}


def test_an_invitation_that_lowercases_too_long_is_refused_not_a_server_error(alice, client_for):
    response = client_for("alice", "acme").post(
        INVITATIONS, {"user": "\u0130" * 254, "role": "member"}, format="json"
    )
    assert response.status_code == 400, response.content
    assert not Invitation.all_tenants.exists()


def test_invitations_from_a_deactivated_admin_hold_no_seats(alice, acme, client_for, settings):
    settings.PLANS = {"four": {"label": "Four", "limits": {"members": 4}}}
    acme.plan = "four"
    acme.save()
    carol = _user("carol", a=(acme, Membership.Role.ADMIN))
    carols = client_for("carol", "acme")
    for name in ("x1@example.com", "x2@example.com"):
        sent = carols.post(INVITATIONS, {"user": name, "role": "member"}, format="json")
        assert sent.status_code == 201, sent.content
    assert plans.usage(acme)["members"]["used"] == 4
    carol.is_active = False
    carol.save()
    assert plans.usage(acme)["members"]["used"] == 2
    owner = client_for("alice", "acme")
    listed = owner.get(INVITATIONS).json()
    rows = listed["results"] if isinstance(listed, dict) else listed
    assert rows == []
    sent = owner.post(INVITATIONS, {"user": "y@example.com", "role": "member"}, format="json")
    assert sent.status_code == 201, sent.content
    # Sending one of hers again takes a seat it didn't hold.
    again = owner.post(INVITATIONS, {"user": "x1@example.com", "role": "member"}, format="json")
    assert again.status_code == 201, again.content
    assert plans.usage(acme)["members"]["used"] == 4
