"""Invite links: make them, look one up from its token, and join through one."""

from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from audit.log import Action, record

from . import plans
from .models import Invitation, InviteLink, Membership, Tenant

GONE = "This invite link has expired or been used up. Ask for a new one."


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _fresh(actor: Membership) -> Membership:
    """The actor's membership now, locked after the tenant (stale ones could
    have been demoted while the request ran)."""
    from .members import _fresh as fresh

    Tenant.objects.select_for_update(no_key=True).filter(pk=actor.tenant_id).first()
    return fresh(actor)


@transaction.atomic
def create(actor: Membership, *, role: str, days: int, max_uses, allowed_domain: str):
    """Return ``(link, token)``. Owners and admins only; only owners can hand out admin."""
    actor = _fresh(actor)
    if not actor.can_manage:
        raise PermissionDenied("Only tenant owners and admins can make invite links.")
    if role == Membership.Role.ADMIN and actor.role != Membership.Role.OWNER:
        raise PermissionDenied("Only owners can make links that join as admin.")
    token = secrets.token_urlsafe(24)
    link = InviteLink.objects.create(
        token_hash=_hash(token),
        role=role,
        max_uses=max_uses,
        allowed_domain=allowed_domain.lower().lstrip("@"),
        created_by=actor.user,
        expires_at=timezone.now() + timedelta(days=days),
    )
    record(
        actor.tenant,
        Action.INVITE_LINK_CREATED,
        actor=actor.user,
        target=link,
        data={
            "role": role,
            "max_uses": max_uses,
            "allowed_domain": link.allowed_domain,
            "days": days,
        },
    )
    return link, token


@transaction.atomic
def revoke(actor: Membership, link: InviteLink) -> None:
    actor = _fresh(actor)
    if not actor.can_manage:
        raise PermissionDenied("Only tenant owners and admins can revoke invite links.")
    if link.role == Membership.Role.ADMIN and actor.role != Membership.Role.OWNER:
        raise PermissionDenied("Only owners can revoke links that join as admin.")
    # Locked and read afresh (as joining locks it): revoked twice at once, the
    # second is a 404 and isn't logged again.
    link = InviteLink.objects.select_for_update().filter(pk=link.pk).first()
    if link is None:
        raise NotFound("This link was revoked.")
    record(
        actor.tenant,
        Action.INVITE_LINK_REVOKED,
        actor=actor.user,
        data={"role": link.role, "uses": link.uses},
    )
    link.delete()


def creator_still_entitled():
    """Whoever made the link may still make it: an owner, or an admin for a member
    link. Like an invitation, a link is only as good as its maker's authority when
    it is used, so a demoted, removed or deleted maker's links stop working."""
    maker = Membership.objects.filter(
        tenant=OuterRef("tenant"), user=OuterRef("created_by"), user__is_active=True
    )
    return Exists(maker.filter(role=Membership.Role.OWNER)) | (
        Q(role=Membership.Role.MEMBER) & Exists(maker.filter(role=Membership.Role.ADMIN))
    )


def find(token: str, *, lock: bool = False) -> InviteLink:
    """The usable link for ``token``, across tenants. 404 if unknown, used up or expired."""
    if not isinstance(token, str) or not 16 <= len(token) <= 64:
        raise NotFound(GONE)
    links = InviteLink.all_tenants.select_related("tenant")
    if lock:
        links = links.select_for_update(of=("self",))
    link = (
        links.filter(token_hash=_hash(token), tenant__is_active=True)
        .filter(creator_still_entitled())
        .first()
    )
    if link is None or not link.is_usable:
        raise NotFound(GONE)
    return link


def domain_ok(link: InviteLink, user) -> bool:
    if not link.allowed_domain:
        return True
    from accounts.emails import is_verified

    email = (user.email or "").lower()
    return is_verified(user) and email.rsplit("@", 1)[-1] == link.allowed_domain


@transaction.atomic
def join(user, token: str) -> tuple[Membership, bool]:
    """Join the link's tenant. Returns ``(membership, joined_now)``; already a member is fine."""
    # The tenant locked first, whatever its plan, as accepting an invitation and
    # inviting lock it: joining both ways at once then takes turns, instead of
    # each waiting on the other's rows (a deadlock, then a 500).
    Tenant.objects.select_for_update(no_key=True).filter(pk=find(token).tenant_id).first()
    link = find(token, lock=True)
    existing = Membership.objects.filter(user=user, tenant=link.tenant).first()
    if existing is not None:
        return existing, False
    if not domain_ok(link, user):
        raise ValidationError(
            {
                "detail": f"This link is for people with a confirmed @{link.allowed_domain} "
                "email address. Confirm yours on the Account page first.",
                "code": "domain_mismatch",
            }
        )

    # Members, plus other people's pending invitations: those seats are promised.
    # (One to this same person already holds the seat they are about to fill.)
    def used() -> int:
        theirs = Invitation.all_tenants.filter(tenant=link.tenant, invitee=user)
        return (
            plans.COUNTERS["members"](link.tenant)
            - theirs.filter(expires_at__gt=timezone.now()).count()
        )

    plans.enforce(link.tenant, "members", used=used)
    try:
        with transaction.atomic():
            membership = Membership.objects.create(user=user, tenant=link.tenant, role=link.role)
    except IntegrityError:
        # Joined another way at the same moment (an invitation, another link).
        existing = Membership.objects.filter(user=user, tenant=link.tenant).first()
        if existing is None:
            raise
        return existing, False
    # They're in, so their pending invitations here are spent and free their seats.
    Invitation.all_tenants.filter(tenant=link.tenant, invitee=user).delete()
    InviteLink.all_tenants.filter(pk=link.pk).update(uses=link.uses + 1)
    record(
        link.tenant,
        Action.MEMBER_JOINED,
        actor=user,
        target=user,
        data={"role": membership.role, "via": "invite_link"},
    )
    return membership, True
