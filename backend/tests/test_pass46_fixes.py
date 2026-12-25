"""Fixes from the 46th bug-hunt pass (backend): operators' edits in Django admin
withdraw the invitations they leave nobody able to accept."""

from types import SimpleNamespace

import pytest
from django.contrib.admin.sites import site

from audit.log import Action
from audit.models import AuditEvent
from tenancy.models import Invitation, Membership, Tenant

from .conftest import _user

pytestmark = pytest.mark.django_db
INVITATIONS = "/api/invitations/"


@pytest.fixture
def carol(acme, client_for):
    """An admin of acme with two invitations out."""
    carol = _user("carol", a=(acme, Membership.Role.ADMIN))
    carols = client_for("carol", "acme")
    for name in ("x1@example.com", "x2@example.com"):
        sent = carols.post(INVITATIONS, {"user": name, "role": "member"}, format="json")
        assert sent.status_code == 201, sent.content
    return carol


@pytest.fixture
def operator(admin_user):
    return SimpleNamespace(user=admin_user)


def withdrawn():
    return sorted(
        (e.data["identifier"], e.data.get("by_operator"), e.data.get("account_deleted"))
        for e in AuditEvent.all_tenants.filter(action=Action.INVITATION_REVOKED)
    )


def test_demoting_in_the_membership_admin(alice, acme, carol, operator):
    membership = Membership.objects.get(user=carol, tenant=acme)
    membership.role = Membership.Role.MEMBER
    site._registry[Membership].save_model(operator, membership, None, True)
    assert not Invitation.all_tenants.exists()
    assert withdrawn() == [("x1@example.com", True, None), ("x2@example.com", True, None)]


def test_removing_in_the_membership_admin(alice, acme, carol, operator):
    membership = Membership.objects.get(user=carol, tenant=acme)
    site._registry[Membership].delete_model(operator, membership)
    assert not Invitation.all_tenants.exists()


def test_removing_several_in_the_membership_admin(alice, acme, carol, operator):
    chosen = Membership.objects.filter(user=carol)
    site._registry[Membership].delete_queryset(operator, chosen)
    assert not Invitation.all_tenants.exists()


def test_changing_the_tenants_member_rows(alice, acme, carol, operator):
    membership = Membership.objects.get(user=carol, tenant=acme)
    membership.role = Membership.Role.MEMBER
    formset = SimpleNamespace(
        model=Membership,
        forms=[SimpleNamespace(instance=membership)],
        save=lambda: membership.save(),
        changed_objects=[(membership, ["role"])],
        deleted_objects=[],
    )
    site._registry[Tenant].save_formset(operator, None, formset, True)
    assert not Invitation.all_tenants.exists()


def test_an_admin_still_admin_keeps_their_invitations(alice, acme, carol, operator):
    membership = Membership.objects.get(user=carol, tenant=acme)
    site._registry[Membership].save_model(operator, membership, None, True)
    assert Invitation.all_tenants.count() == 2


def test_deleting_the_account_another_way_than_through_the_app(alice, acme, carol):
    carol.delete()
    assert not Invitation.all_tenants.exists()
    assert withdrawn() == [("x1@example.com", None, True), ("x2@example.com", None, True)]
