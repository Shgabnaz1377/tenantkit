"""Closing tenants and deleting accounts.

* **Closing a tenant** (owners only) takes effect at once: the tenant stops
  resolving, every member's tokens for it stop working, and it disappears
  from tenant lists. Its data is kept for ``TENANT_PURGE_AFTER_DAYS`` (an
  operator can reopen it in the Django admin), then ``purge_closed_tenants``
  deletes it for good.
* **Deleting an account** removes the user. Anything they owned alone goes
  with them: a tenant where they are the only member is closed. A tenant
  with other members but no other owner blocks the deletion, because
  someone has to be left in charge; the user must promote someone first.
  History keeps their name (audit events store it as text).
"""

from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from audit.log import Action, record

from .context import no_tenant
from .models import Membership, Tenant

Role = Membership.Role


def close_tenant(actor: Membership) -> Tenant:
    if actor.role != Role.OWNER:
        raise PermissionDenied("Only owners can close a tenant.")
    tenant = actor.tenant
    with transaction.atomic():
        record(tenant, Action.TENANT_CLOSED, actor=actor.user)
        _close(tenant)
    return tenant


def _close(tenant: Tenant) -> None:
    Tenant.objects.filter(pk=tenant.pk).update(is_active=False, closed_at=timezone.now())


def blocking_tenants(user) -> list[Tenant]:
    """Tenants that would be left with members but no owner if ``user`` went."""
    blocking = []
    for membership in Membership.objects.filter(
        user=user, role=Role.OWNER, tenant__is_active=True
    ).select_related("tenant"):
        others = Membership.objects.filter(tenant=membership.tenant).exclude(user=user)
        if others.exists() and not others.filter(role=Role.OWNER).exists():
            blocking.append(membership.tenant)
    return blocking


def delete_account(user) -> list[str]:
    """Delete ``user``; returns the slugs of the tenants closed with them."""
    with no_tenant(), transaction.atomic():
        blocking = blocking_tenants(user)
        if blocking:
            names = ", ".join(t.name for t in blocking)
            raise ValidationError(
                {
                    "detail": (
                        f"You are the only owner of {names}, which has other members. "
                        "Make one of them an owner, or close the tenant, first."
                    ),
                    "code": "sole_owner",
                }
            )
        closed = []
        for membership in Membership.objects.filter(
            user=user, tenant__is_active=True
        ).select_related("tenant"):
            others = Membership.objects.filter(tenant=membership.tenant).exclude(user=user)
            if others.exists():
                record(
                    membership.tenant,
                    Action.MEMBER_LEFT,
                    actor=user,
                    target=user,
                    data={"role": membership.role, "account_deleted": True},
                )
            else:
                record(membership.tenant, Action.TENANT_CLOSED, actor=user)
                _close(membership.tenant)
                closed.append(membership.tenant.slug)
        user.delete()
    return closed


def purge_closed_tenants(now=None) -> int:
    """Delete tenants closed longer ago than ``TENANT_PURGE_AFTER_DAYS``, with all their data."""
    cutoff = (now or timezone.now()) - timedelta(days=settings.TENANT_PURGE_AFTER_DAYS)
    purged = 0
    with no_tenant():
        for tenant in Tenant.objects.filter(is_active=False, closed_at__lt=cutoff):
            tenant.delete()  # Cascades to memberships, invitations, theme and every scoped row.
            purged += 1
    return purged
