"""Rules for managing who belongs to a tenant, and with which role.

The views stay thin; every decision about who may add, promote, demote or
remove whom lives here so it can be read (and tested) in one place.

* Owners and admins manage members. Plain members can only see the list and
  leave the tenant themselves.
* Only owners can create owners, change an owner's role or remove an owner.
* A tenant always keeps at least one owner. The check locks the tenant's
  owner rows, so two owners demoting each other at the same time cannot
  leave the tenant without one.
"""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from audit.log import Action, record

from .models import Membership, Tenant

Role = Membership.Role


def _is_owner(membership: Membership) -> bool:
    return membership.role == Role.OWNER


def _require_manager(actor: Membership) -> None:
    if not actor.can_manage:
        raise PermissionDenied("Only tenant owners and admins can manage members.")


def _ensure_another_owner(tenant: Tenant, leaving: Membership) -> None:
    """Raise unless ``tenant`` keeps an owner after ``leaving`` stops being one."""
    owners = Membership.objects.select_for_update().filter(tenant=tenant, role=Role.OWNER)
    if not owners.exclude(pk=leaving.pk).exists():
        raise ValidationError(
            {"detail": "A tenant needs at least one owner. Make someone else owner first."}
        )


def find_user(identifier: str):
    """Look a user up by username or email (case-insensitive)."""
    identifier = identifier.strip()
    user = (
        get_user_model()
        .objects.filter(Q(username__iexact=identifier) | Q(email__iexact=identifier))
        .filter(is_active=True)
        .order_by("pk")
        .first()
    )
    if user is None:
        raise NotFound(f"No active user matches '{identifier}'.")
    return user


@transaction.atomic
def add_member(actor: Membership, identifier: str, role: str) -> Membership:
    _require_manager(actor)
    if role == Role.OWNER and not _is_owner(actor):
        raise PermissionDenied("Only owners can add another owner.")
    user = find_user(identifier)
    membership, created = Membership.objects.get_or_create(
        user=user, tenant=actor.tenant, defaults={"role": role}
    )
    if not created:
        raise ValidationError({"user": [f"'{user.username}' is already a member."]})
    record(
        actor.tenant,
        Action.MEMBER_ADDED,
        actor=actor.user,
        target=user,
        data={"role": role},
    )
    return membership


@transaction.atomic
def change_role(actor: Membership, target: Membership, role: str) -> Membership:
    _require_manager(actor)
    if role == target.role:
        return target
    touches_owner = role == Role.OWNER or _is_owner(target)
    if touches_owner and not _is_owner(actor):
        raise PermissionDenied("Only owners can grant or take away the owner role.")
    if _is_owner(target):
        _ensure_another_owner(actor.tenant, target)
    previous = target.role
    target.role = role
    target.save(update_fields=["role"])
    record(
        actor.tenant,
        Action.MEMBER_ROLE_CHANGED,
        actor=actor.user,
        target=target.user,
        data={"from": previous, "to": role},
    )
    return target


@transaction.atomic
def remove_member(actor: Membership, target: Membership) -> None:
    leaving_self = actor.pk == target.pk
    if not leaving_self:
        _require_manager(actor)
        if _is_owner(target) and not _is_owner(actor):
            raise PermissionDenied("Only owners can remove an owner.")
    if _is_owner(target):
        _ensure_another_owner(actor.tenant, target)
    action = Action.MEMBER_LEFT if leaving_self else Action.MEMBER_REMOVED
    record(actor.tenant, action, actor=actor.user, target=target.user, data={"role": target.role})
    target.delete()
