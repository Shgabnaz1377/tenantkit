"""Putting things in people's inboxes."""

from __future__ import annotations

from .models import Notification


def notify(
    users,
    kind: str,
    *,
    tenant=None,
    actor=None,
    data: dict | None = None,
    comment=None,
    invitation=None,
    project=None,
    api_key=None,
) -> int:
    """One notification each for ``users`` (never the actor); returns how many."""
    actor_name = actor.get_username() if actor is not None else ""
    rows = [
        Notification(
            user=user,
            tenant=tenant,
            kind=kind,
            actor_username=actor_name,
            data=data or {},
            comment=comment,
            invitation=invitation,
            project=project,
            api_key=api_key,
        )
        for user in users
        if actor is None or user.pk != actor.pk
    ]
    Notification.objects.bulk_create(rows)
    return len(rows)


def visible_to(user):
    """``user``'s notifications that still make sense: from tenants they are still in,
    plus invitations (to tenants they aren't in yet) and ones with no tenant."""
    from django.db.models import F, Q
    from django.utils import timezone

    from accounts.two_factor import is_enabled
    from tenancy.models import Membership

    tenants = Membership.objects.filter(user=user, tenant__is_active=True)
    # Not tenants that ask for two-factor this user lacks: they can't open those, so
    # their lines (a comment's excerpt, a project's name) are shut out too.
    if not is_enabled(user):
        tenants = tenants.filter(tenant__require_two_factor=False)
    tenants = tenants.values("tenant_id")
    invitation = Q(
        kind=Notification.Kind.INVITATION,
        tenant__is_active=True,
        invitation__declined_at__isnull=True,
        invitation__expires_at__gt=timezone.now(),
        # Still theirs: an invitation by email moves to whoever confirms the address
        # next, once its account has moved to another (members.claim_invitations).
        invitation__invitee_id=F("user_id"),
    ) & (
        ~Q(invitation__identifier__contains="@")
        | Q(invitation__invitee__verified_email__email__iexact=F("invitation__identifier"))
    )
    # A mention hides while its project is in the trash (and goes when it's purged).
    in_my_tenants = ~Q(kind=Notification.Kind.INVITATION) & (
        Q(tenant__isnull=True) | Q(tenant_id__in=tenants)
    )
    live = Q(comment__isnull=True) | Q(comment__project__deleted_at__isnull=True)
    # A line about a project hides while it is in the trash; a due reminder also
    # once the project is done or archived, or no longer theirs.
    live &= Q(project__isnull=True) | Q(project__deleted_at__isnull=True)
    live &= ~Q(kind=Notification.Kind.PROJECT_DUE) | Q(
        project__status="active", project__owner_id=F("user_id")
    )
    return Notification.objects.filter(user=user).filter((invitation | in_my_tenants) & live)
