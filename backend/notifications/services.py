"""Putting things in people's inboxes."""

from __future__ import annotations

from .models import Notification


def notify(users, kind: str, *, tenant=None, actor=None, data: dict | None = None) -> int:
    """One notification each for ``users`` (never the actor); returns how many."""
    actor_name = actor.get_username() if actor is not None else ""
    rows = [
        Notification(
            user=user, tenant=tenant, kind=kind, actor_username=actor_name, data=data or {}
        )
        for user in users
        if actor is None or user.pk != actor.pk
    ]
    Notification.objects.bulk_create(rows)
    return len(rows)


def visible_to(user):
    """``user``'s notifications that still make sense: from tenants they are still in,
    plus invitations (to tenants they aren't in yet) and ones with no tenant."""
    from django.db.models import Q

    from tenancy.models import Membership

    tenants = Membership.objects.filter(user=user, tenant__is_active=True).values("tenant_id")
    return Notification.objects.filter(user=user).filter(
        Q(tenant__isnull=True) | Q(kind=Notification.Kind.INVITATION) | Q(tenant_id__in=tenants)
    )
