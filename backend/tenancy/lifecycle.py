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

import logging
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Value
from django.db.models.functions import Coalesce
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework_simplejwt.token_blacklist.models import OutstandingToken

from audit.log import Action, record

from .context import no_tenant
from .models import Invitation, Membership, Tenant

logger = logging.getLogger(__name__)

Role = Membership.Role


def close_tenant(actor: Membership) -> Tenant:
    if actor.role != Role.OWNER:
        raise PermissionDenied("Only owners can close a tenant.")
    tenant = actor.tenant
    with transaction.atomic():
        # Locked and read afresh: closed twice at once (a double click, two
        # owners), the second finds it closed and logs (and sends) nothing more.
        # The tenant before the membership, as the admin saves them.
        current = Tenant.objects.select_for_update(no_key=True).filter(pk=tenant.pk).first()
        still_owner(actor, "Only owners can close a tenant.")
        if current is None or not current.is_active:
            return current or tenant
        record(tenant, Action.TENANT_CLOSED, actor=actor.user)
        _close(tenant)
    return tenant


def still_owner(actor: Membership, refusal: str) -> None:
    """Refuse unless ``actor`` is an owner now, not just when the request began:
    demoted or removed meanwhile, their authority went with it. Locked (after
    the tenant, as the admin takes them), so the change can't land until this
    commits."""
    if not Membership.objects.select_for_update().filter(pk=actor.pk, role=Role.OWNER).exists():
        raise PermissionDenied(refusal)


def _close(tenant: Tenant) -> None:
    # Coalesce: closing an already closed tenant must not restart its grace period.
    Tenant.objects.filter(pk=tenant.pk).update(
        is_active=False, closed_at=Coalesce("closed_at", Value(timezone.now()))
    )
    # Webhooks still waiting would otherwise wait for good (and all go out at once
    # if the tenant is reopened). Its own tenant.closed still goes.
    from webhooks.models import Delivery

    Delivery.all_tenants.filter(endpoint__tenant=tenant, status=Delivery.Status.PENDING).exclude(
        event_type="tenant.closed"
    ).update(status=Delivery.Status.FAILED, next_attempt_at=None, error="The tenant was closed.")


def blocking_tenants(user) -> list[Tenant]:
    """Tenants that would be left with members but no owner if ``user`` went.

    Suspended tenants (inactive but not closed) count too: an operator may turn
    them back on. Must run inside a transaction: the owner rows are locked, so
    two owners deleting their accounts at once (or one being demoted meanwhile,
    see ``members._ensure_another_owner``) can't each count on the other.
    """
    # Every tenant of theirs locked first (by pk), before any membership: the order
    # closing a tenant, joining and accepting take them. Also keeps a join from
    # landing in a tenant that delete_account then closes as having nobody else.
    list(
        Tenant.objects.select_for_update(no_key=True)
        .filter(pk__in=Membership.objects.filter(user=user).values("tenant_id"))
        .order_by("pk")
    )
    blocking = []
    for membership in (
        Membership.objects.filter(user=user, role=Role.OWNER, tenant__closed_at__isnull=True)
        .select_related("tenant")
        .order_by("tenant_id")
    ):
        owners = list(
            Membership.objects.select_for_update(of=("self",))  # Not the users' rows.
            .filter(tenant=membership.tenant, role=Role.OWNER)
            .select_related("user")
            .order_by("pk")
        )
        others = Membership.objects.filter(tenant=membership.tenant).exclude(user=user)
        # Only owners who can sign in count (see members._ensure_another_owner).
        if others.exists() and not any(o.user_id != user.pk and o.user.is_active for o in owners):
            blocking.append(membership.tenant)
    return blocking


def delete_account(user) -> list[str]:
    """Delete ``user``; returns the slugs of the tenants closed with them.

    Invitations they sent and nobody has accepted are withdrawn (and logged):
    an invitation is only as good as its sender's standing, so they would
    otherwise linger as "pending" for the tenant while nobody can accept them.
    """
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
        for invitation in Invitation.all_tenants.filter(invited_by=user).select_related("tenant"):
            record(
                invitation.tenant,
                Action.INVITATION_REVOKED,
                actor=user,
                data={
                    "identifier": invitation.identifier,
                    "role": invitation.role,
                    "account_deleted": True,
                },
            )
            invitation.delete()
        closed = []
        for membership in Membership.objects.filter(user=user).select_related("tenant"):
            tenant = membership.tenant
            others = Membership.objects.filter(tenant=tenant).exclude(user=user)
            if others.exists():
                record(
                    tenant,
                    Action.MEMBER_LEFT,
                    actor=user,
                    target=user,
                    data={"role": membership.role, "account_deleted": True},
                )
            elif tenant.closed_at is None:
                # Alone in it (active or suspended): close it so the purge removes it.
                record(tenant, Action.TENANT_CLOSED, actor=user)
                _close(tenant)
                closed.append(tenant.slug)
        # simplejwt keeps token rows (user set to NULL); drop them, and the device
        # and address details that hang off them, with the account.
        OutstandingToken.objects.filter(user=user).delete()
        user.delete()
    return closed


def _closed_before(cutoff) -> list:
    return list(Tenant.objects.filter(is_active=False, closed_at__lt=cutoff))


def purge_closed_tenants(now=None) -> int:
    """Delete tenants closed longer ago than ``TENANT_PURGE_AFTER_DAYS``, with all their data."""
    cutoff = (now or timezone.now()) - timedelta(days=settings.TENANT_PURGE_AFTER_DAYS)
    purged = 0
    with no_tenant():
        for tenant in _closed_before(cutoff):
            try:
                purged += _purge(tenant, cutoff)
            except Exception:
                # One that won't go must not keep the others past their date.
                logger.exception("Could not purge tenant %s", tenant.pk)
    return purged


@transaction.atomic
def _purge(tenant, cutoff) -> int:
    """Delete ``tenant`` if it is still closed since before ``cutoff``; 1 if it was."""
    from webhooks.models import Endpoint

    # Still closed, and long enough: an operator may have reopened it since the
    # list was read. Locked, so a reopen can't land in between.
    still = Tenant.objects.select_for_update().filter(
        pk=tenant.pk, is_active=False, closed_at__lt=cutoff
    )
    if not still.exists():
        return 0
    # Its webhook endpoints locked before their deliveries go, the order a worker
    # recording a result takes (see webhooks.dispatch).
    list(Endpoint.all_tenants.select_for_update().filter(tenant=tenant))
    tenant.delete()  # Cascades to memberships, invitations, theme and scoped rows.
    return 1
