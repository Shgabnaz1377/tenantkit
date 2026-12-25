"""Fixes from the 48th bug-hunt pass (backend)."""

from types import SimpleNamespace

import pytest
from django.contrib.admin.sites import site
from django.contrib.auth import get_user_model

from accounts.emails import mark_verified
from projects.models import Project
from tenancy.members import invitations_for
from tenancy.models import Invitation, Membership, Tenant

from .conftest import _user
from .test_pass46_fixes import carol, operator  # noqa: F401  (fixtures)

pytestmark = pytest.mark.django_db
INVITATIONS = "/api/invitations/"


def test_an_email_invitation_follows_the_address_not_an_account_that_left_it(
    alice, acme, client_for, mailoutbox
):
    from tenancy.tasks import send_invitation_email

    erin = _user("erin")
    mark_verified(erin)
    sent = client_for("alice", "acme").post(
        INVITATIONS, {"user": "erin@example.com", "role": "member"}, format="json"
    )
    assert sent.status_code == 201, sent.content
    # Erin moves her account to another address...
    erin.email = "erin@elsewhere.example"
    erin.save()
    mark_verified(erin)
    mailoutbox.clear()
    assert send_invitation_email(Invitation.all_tenants.get().pk) is False
    # ...and someone else confirms the one the invitation went to.
    fay = get_user_model().objects.create_user(username="fay", email="erin@example.com")
    mark_verified(fay)
    assert [i.tenant.slug for i in invitations_for(fay)] == ["acme"]
    assert list(invitations_for(erin)) == []


def csv_import(session, text):
    return session.post("/api/projects/import/", {"csv": text}, format="json")


def test_an_import_finds_owners_as_a_hand_on_does(alice, acme, client_for):
    upper = _user("Max", a=(acme, Membership.Role.MEMBER))
    lower = get_user_model().objects.create_user(username="max", email="m2@example.com")
    Membership.objects.create(user=lower, tenant=acme, role=Membership.Role.MEMBER)
    response = csv_import(
        client_for("alice", "acme"), "name,owner\nOne,Max\nTwo,max\nThree,ALICE\n"
    )
    assert response.status_code == 201, response.content
    owners = dict(Project.all_tenants.values_list("name", "owner__username"))
    assert owners == {"One": "Max", "Two": "max", "Three": "alice"}
    assert upper.pk != lower.pk


def test_an_import_refuses_an_owner_named_only_ambiguously(alice, acme, client_for):
    _user("Max", a=(acme, Membership.Role.MEMBER))
    lower = get_user_model().objects.create_user(username="max", email="m2@example.com")
    Membership.objects.create(user=lower, tenant=acme, role=Membership.Role.MEMBER)
    response = csv_import(client_for("alice", "acme"), "name,owner\nOne,MAX\n")
    assert response.status_code == 400, response.content
    assert "owner must be" in str(response.json())
    assert not Project.all_tenants.exists()


def test_a_row_edited_and_deleted_in_one_go_withdraws_for_its_person(
    alice,
    acme,
    carol,  # noqa: F811
    operator,  # noqa: F811
):
    membership = Membership.objects.get(user=carol, tenant=acme)
    membership.user = _user("dave")
    formset = SimpleNamespace(
        model=Membership,
        forms=[SimpleNamespace(instance=membership)],
        save=lambda: membership.delete(),
        changed_objects=[],
        deleted_objects=[membership],
    )
    site._registry[Tenant].save_formset(operator, None, formset, True)
    assert not Invitation.all_tenants.exists()


def test_the_invitation_line_leaves_the_inbox_of_an_account_it_left(alice, acme, client_for):
    from notifications.services import visible_to

    erin = _user("erin")
    mark_verified(erin)
    client_for("alice", "acme").post(
        INVITATIONS, {"user": "erin@example.com", "role": "member"}, format="json"
    )
    assert [n.kind for n in visible_to(erin)] == ["invitation"]
    erin.email = "erin@elsewhere.example"
    erin.save()
    mark_verified(erin)
    assert list(visible_to(erin)) == []
    # Invited by name, the line stays whatever the address.
    client_for("alice", "acme").post(INVITATIONS, {"user": "erin", "role": "member"}, format="json")
    assert [n.kind for n in visible_to(erin)] == ["invitation"]
