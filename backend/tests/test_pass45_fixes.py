"""Fixes from the 45th bug-hunt pass (backend)."""

import pytest
from django.contrib.auth import get_user_model

from accounts.emails import mark_verified
from audit.log import Action
from audit.models import AuditEvent
from notifications.models import Notification
from projects.mentions import MAX_MENTIONS, mentioned_user_ids
from tenancy import plans
from tenancy.models import Invitation, Membership

from .conftest import _user
from .test_mentions import PROJECTS, commit, say  # noqa: F401  (commit is a fixture)

pytestmark = pytest.mark.django_db
INVITATIONS = "/api/invitations/"


def test_a_deactivated_look_alike_does_not_hide_the_active_member(acme):
    gone = _user("Max", a=(acme, Membership.Role.MEMBER))
    gone.is_active = False
    gone.save()
    here = get_user_model().objects.create_user(username="max", email="m2@example.com")
    Membership.objects.create(user=here, tenant=acme, role=Membership.Role.MEMBER)
    assert mentioned_user_ids(acme, "thanks @MAX") == {here.pk}
    assert mentioned_user_ids(acme, "thanks @Max") == {here.pk}


def test_deactivating_an_admin_withdraws_their_invitations_for_good(
    alice, acme, client_for, settings
):
    settings.PLANS = {"four": {"label": "Four", "limits": {"members": 4}}}
    acme.plan = "four"
    acme.save()
    carol = _user("carol", a=(acme, Membership.Role.ADMIN))
    carols = client_for("carol", "acme")
    for name in ("x1@example.com", "x2@example.com"):
        sent = carols.post(INVITATIONS, {"user": name, "role": "member"}, format="json")
        assert sent.status_code == 201, sent.content
    carol.is_active = False
    carol.save()
    assert not Invitation.all_tenants.exists()
    logged = AuditEvent.all_tenants.filter(action=Action.INVITATION_REVOKED)
    assert sorted(e.data["identifier"] for e in logged) == ["x1@example.com", "x2@example.com"]
    assert all(e.data["inviter_deactivated"] for e in logged)
    owner = client_for("alice", "acme")
    for name in ("y1@example.com", "y2@example.com"):
        sent = owner.post(INVITATIONS, {"user": name, "role": "member"}, format="json")
        assert sent.status_code == 201, sent.content
    # Turned on again: nothing comes back to push the tenant over its limit.
    carol.is_active = True
    carol.save()
    assert plans.usage(acme)["members"]["used"] == 4


def test_saving_an_account_that_stays_active_withdraws_nothing(alice, acme, client_for):
    client_for("alice", "acme").post(
        INVITATIONS, {"user": "x@example.com", "role": "member"}, format="json"
    )
    alice.first_name = "Alice"
    alice.save()
    alice.save(update_fields=["last_login"])
    assert Invitation.all_tenants.count() == 1


def test_no_invitation_mail_once_the_sender_may_no_longer_send_it(
    alice, acme, client_for, mailoutbox
):
    from tenancy.tasks import send_invitation_email

    carol = _user("carol", a=(acme, Membership.Role.ADMIN))
    erin = _user("erin")
    mark_verified(erin)
    sent = client_for("carol", "acme").post(
        INVITATIONS, {"user": "erin", "role": "member"}, format="json"
    )
    assert sent.status_code == 201, sent.content
    # Gone without a save (a bulk update, say), before the queued mail runs.
    get_user_model().objects.filter(pk=carol.pk).update(is_active=False)
    mailoutbox.clear()
    assert send_invitation_email(Invitation.all_tenants.get().pk) is False
    assert mailoutbox == []


def test_an_edit_keeps_the_line_of_everyone_the_comment_still_names(
    alice,
    acme,
    client_for,
    commit,  # noqa: F811
):
    mark_verified(alice)
    owner = client_for("alice", "acme")
    project = owner.post(PROJECTS, {"name": "Apollo"}, format="json").json()["id"]
    early = _user("early", a=(acme, Membership.Role.MEMBER))  # The lowest id.
    named = [_user(f"m{i}", a=(acme, Membership.Role.MEMBER)) for i in range(MAX_MENTIONS)]
    body = " ".join(f"@{u.username}" for u in named)
    comment = say(owner, project, body, commit)
    assert Notification.objects.filter(kind="mention").count() == MAX_MENTIONS
    with commit():
        response = owner.patch(
            f"{PROJECTS}{project}/comments/{comment['id']}/",
            {"body": f"@{early.username} {body}"},
            format="json",
        )
    assert response.status_code == 200, response.content
    kept = set(Notification.objects.filter(kind="mention").values_list("user_id", flat=True))
    assert {u.pk for u in named} <= kept
