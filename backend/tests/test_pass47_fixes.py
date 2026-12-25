"""Fixes from the 47th bug-hunt pass (backend): a member row moved to another
person in Django admin withdraws the invitations of the person it belonged to."""

from types import SimpleNamespace

import pytest
from django.contrib.admin.sites import site

from tenancy.models import Invitation, Membership, Tenant

from .conftest import _user
from .test_pass46_fixes import carol, operator  # noqa: F401  (fixtures)

pytestmark = pytest.mark.django_db


def test_moving_a_row_to_someone_else_in_the_membership_admin(
    alice,
    acme,
    carol,  # noqa: F811
    operator,  # noqa: F811
):
    dave = _user("dave")
    membership = Membership.objects.get(user=carol, tenant=acme)
    membership.user = dave  # Still an admin row, now dave's.
    site._registry[Membership].save_model(operator, membership, None, True)
    assert not Invitation.all_tenants.exists()


def test_moving_a_row_to_someone_else_in_the_tenants_member_rows(
    alice,
    acme,
    carol,  # noqa: F811
    operator,  # noqa: F811
):
    dave = _user("dave")
    membership = Membership.objects.get(user=carol, tenant=acme)
    membership.user = dave
    formset = SimpleNamespace(
        model=Membership,
        forms=[SimpleNamespace(instance=membership)],
        save=lambda: membership.save(),
        changed_objects=[(membership, ["user"])],
        deleted_objects=[],
    )
    site._registry[Tenant].save_formset(operator, None, formset, True)
    assert not Invitation.all_tenants.exists()
