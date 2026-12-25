"""Rules for managing who belongs to a tenant, and with which role.

The views stay thin; every decision about who may add, promote, demote or
remove whom lives here so it can be read (and tested) in one place.

* Nobody joins a tenant without agreeing: owners and admins send an
  invitation, and the invited person accepts or declines it.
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
from django.db.models import Exists, F, OuterRef, Q
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from audit.log import Action, record

from . import plans
from .models import Invitation, Membership, Tenant

Role = Membership.Role


def _is_owner(membership: Membership) -> bool:
    return membership.role == Role.OWNER


def _locked(actor: Membership, target: Membership) -> tuple[Membership, Membership]:
    """Both memberships as they are now, locked (in id order, so two members acting
    on each other can't deadlock). Roles checked from the rows loaded earlier could
    be stale: demoted or removed while this request ran."""
    # The tenant's owners too, in the same pk-ordered lock: _ensure_another_owner
    # locks them next, and taking them after these two rows would let two owner
    # changes at once wait on each other (a deadlock, then a 500).
    rows = {
        m.pk: m
        for m in Membership.objects.select_for_update()
        .filter(Q(pk__in={actor.pk, target.pk}) | Q(tenant_id=actor.tenant_id, role=Role.OWNER))
        .order_by("pk")
    }
    if actor.pk not in rows:
        raise PermissionDenied("You are no longer a member of this tenant.")
    if target.pk not in rows:
        raise NotFound("No such member.")
    return rows[actor.pk], rows[target.pk]


def _fresh(actor: Membership) -> Membership:
    """``actor``'s membership as it is now, locked (after the tenant). The one
    loaded with the request may be stale: demoted or removed while it ran."""
    current = Membership.objects.select_for_update().filter(pk=actor.pk).first()
    if current is None:
        raise PermissionDenied("You are no longer a member of this tenant.")
    return current


def _require_manager(actor: Membership) -> None:
    if not actor.can_manage:
        raise PermissionDenied("Only tenant owners and admins can manage members.")


def _ensure_another_owner(tenant: Tenant, leaving: Membership) -> None:
    """Raise unless ``tenant`` keeps an owner after ``leaving`` stops being one."""
    # Lock every owner row (in a fixed order), as lifecycle.blocking_tenants does, so
    # two owners stepping down at once can't each count on the other staying.
    owners = list(
        Membership.objects.select_for_update(of=("self",))  # Not the users' rows.
        .filter(tenant=tenant, role=Role.OWNER)
        .select_related("user")
        .order_by("pk")
    )
    # Another owner who can sign in: a deactivated account's authority is gone,
    # as it is for invitations they sent.
    if not any(owner.pk != leaving.pk and owner.user.is_active for owner in owners):
        raise ValidationError(
            {"detail": "A tenant needs at least one owner. Make someone else owner first."}
        )


def normalize_identifier(identifier: str) -> str:
    """The form invitations are stored and matched under: trimmed and lowercased.

    Only the text decides: two identifiers that happen to name one account stay
    two invitations, or the pending list would tell inviters which names are real.
    Not NFKC-folded: addresses are matched as typed everywhere else (claiming,
    the invitee's own list), and folding can lengthen a name past the column.
    """
    return identifier.strip().lower()


def resolve_invitee(identifier: str):
    """The account an invitation is for, or None. Never reported back to the inviter.

    An identifier with ``@`` is an email address and matches a *verified* address
    only (anyone can type any address at sign-up); anything else matches
    username only. (Sign-up refuses usernames containing ``@``, so a
    stranger can't register someone else's address as a username.) An email that
    more than one account uses matches nobody rather than a guess.
    """
    from accounts.emails import by_username, encodable

    if not encodable(identifier):
        return None  # No account could be called that.
    users = get_user_model().objects.filter(is_active=True)
    if "@" in identifier:
        matches = list(
            users.filter(email__iexact=identifier, verified_email__email__iexact=identifier)[:2]
        )
        return matches[0] if len(matches) == 1 else None
    return by_username(users, identifier)


@transaction.atomic
def invite(actor: Membership, identifier: str, role: str, *, resend: bool = False) -> Invitation:
    """Offer ``identifier`` a place in the actor's tenant.

    The answer is the same whether or not an account matches, so the endpoint
    can't be used to probe for accounts. Inviting the same identifier again
    replaces the earlier invitation (new role, new expiry).
    """
    _require_manager(actor)
    if role == Role.OWNER and not _is_owner(actor):
        raise PermissionDenied("Only owners can invite another owner.")
    typed = identifier.strip()
    identifier = normalize_identifier(identifier)
    from accounts.emails import encodable

    # Lowercasing can lengthen a name ("\u0130" lowers to two characters).
    longest = Invitation._meta.get_field("identifier").max_length
    if not identifier or len(identifier) > longest or not encodable(identifier):
        raise ValidationError({"user": ["Enter a username or email address."]})
    # As typed, not lowercased: with older look-alike names only the exact one
    # matches (see by_username).
    invitee = resolve_invitee(typed)
    # Locked first: two invitations of the same identifier at once (a double click
    # on "Send again") must not both find no earlier one and both insert.
    Tenant.objects.select_for_update(no_key=True).filter(pk=actor.tenant_id).first()
    actor = _fresh(actor)
    _require_manager(actor)
    if role == Role.OWNER and not _is_owner(actor):
        raise PermissionDenied("Only owners can invite another owner.")
    previous = Invitation.objects.filter(identifier=identifier).select_related("invitee").first()
    if (
        resend
        and previous is not None
        and previous.invitee is not None
        and previous.invitee.is_active
        and "@" not in identifier
    ):
        # "Send again" (the identifier as listed, lowercased): for the account it
        # found first. With older look-alike names ("Alice" and "alice") the
        # lowercased text would otherwise name the other one.
        invitee = previous.invitee
    if (
        invitee is not None
        and Membership.objects.filter(user=invitee, tenant=actor.tenant).exists()
    ):
        # Members are visible to admins anyway, so this reveals nothing new.
        raise ValidationError({"user": ["This person is already a member."]})
    # Pending (declined counts: it shows as pending) holds a seat; expired doesn't,
    # and is out of the list, so nobody could withdraw it.
    still_pending = previous is not None and previous.expires_at > timezone.now()
    if still_pending and previous.role == Role.OWNER and not _is_owner(actor):
        # Replacing it would be a way around revoke()'s rule.
        raise PermissionDenied("Only owners can replace an owner invitation.")
    plans.enforce(actor.tenant, "members", adding=0 if still_pending else 1)
    if previous is not None:
        previous.delete()
    invitation = Invitation.objects.create(
        identifier=identifier, invitee=invitee, role=role, invited_by=actor.user
    )
    record(
        actor.tenant,
        Action.MEMBER_INVITED,
        actor=actor.user,
        data={"identifier": identifier, "role": role},
    )
    if invitee is not None:
        from accounts.emails import queue

        from .tasks import send_invitation_email

        queue(send_invitation_email, invitation.pk)
        from notifications.services import notify

        notify(
            [invitee],
            "invitation",
            tenant=actor.tenant,
            actor=actor.user,
            data={"role": role},
            invitation=invitation,  # Withdrawn, accepted or replaced: the line goes too.
        )
    return invitation


def claim_invitations(user) -> int:
    """Give ``user`` the pending invitations to the address they just confirmed.

    Invitations sent to an address before anyone had confirmed it were stored
    without an account, and so were ones matched to an account that has since
    moved to another address. Skipped if another account has confirmed the same
    address too: then the address names nobody in particular.
    """
    from accounts.models import VerifiedEmail

    email = (user.email or "").lower()
    if not email or VerifiedEmail.objects.filter(email__iexact=email).exclude(user=user).exists():
        return 0
    # No other account has this address confirmed (checked above), so an invitee
    # other than ``user`` no longer has it: the invitation is free to claim.
    pending = Invitation.all_tenants.filter(
        identifier=email, declined_at__isnull=True, expires_at__gt=timezone.now()
    )
    return pending.filter(Q(invitee__isnull=True) | ~Q(invitee=user)).update(invitee=user)


@transaction.atomic
def revoke(actor: Membership, invitation: Invitation) -> None:
    _require_manager(actor)
    # Locked (the tenant first, as everywhere) and read afresh: accepted or
    # replaced meanwhile, it isn't there to withdraw, and isn't logged as withdrawn.
    Tenant.objects.select_for_update(no_key=True).filter(pk=actor.tenant_id).first()
    actor = _fresh(actor)
    _require_manager(actor)
    invitation = Invitation.objects.select_for_update().filter(pk=invitation.pk).first()
    if invitation is None:
        raise NotFound("This invitation was accepted or withdrawn meanwhile.")
    if invitation.role == Role.OWNER and not _is_owner(actor):
        raise PermissionDenied("Only owners can withdraw an owner invitation.")
    if invitation.role == Role.OWNER and not _is_owner(actor):
        raise PermissionDenied("Only owners can withdraw an owner invitation.")
    record(
        actor.tenant,
        Action.INVITATION_REVOKED,
        actor=actor.user,
        data={"identifier": invitation.identifier, "role": invitation.role},
    )
    invitation.delete()


def withdraw_unbacked_invitations(tenant, user, *, actor, **why) -> int:
    """Withdraw (and log) the invitations ``user`` sent in ``tenant`` that they may
    no longer send: nobody could accept them, yet they would hold seats and show
    as pending. Returns how many."""
    sent = Invitation.all_tenants.filter(tenant=tenant, invited_by=user)
    role = Membership.objects.filter(tenant=tenant, user=user).values_list("role", flat=True)
    role = role.first()
    if role == Role.ADMIN:
        sent = sent.filter(role=Role.OWNER)  # Admins may still send the others.
    elif role == Role.OWNER:
        return 0
    count = 0
    for invitation in sent:
        record(
            tenant,
            Action.INVITATION_REVOKED,
            actor=actor,
            data={"identifier": invitation.identifier, "role": invitation.role, **why},
        )
        invitation.delete()
        count += 1
    return count


def _inviter_still_entitled():
    """The inviter is still an owner or admin of the tenant, and an owner if the
    invitation is for the owner role. An invitation is only as good as the
    authority of whoever sent it, at the moment it is accepted."""
    # A deactivated account's authority goes with it, though its memberships stay.
    inviter = Membership.objects.filter(
        tenant=OuterRef("tenant"), user=OuterRef("invited_by"), user__is_active=True
    )
    return Exists(inviter.filter(role=Role.OWNER)) | (
        ~Q(role=Role.OWNER) & Exists(inviter.filter(role=Role.ADMIN))
    )


def withdraw_sent_by(user, **why) -> int:
    """Withdraw (and log) every invitation ``user`` sent: their account was
    deactivated or is being deleted (in Django admin, say). Nobody could accept
    them any more, yet they would hold seats and show as pending; and withdrawn,
    they can't come back to life over the plan's limit if the account is turned on
    again. Returns how many."""
    from .context import no_tenant

    count = 0
    with no_tenant():  # Every tenant's, whichever one this runs in.
        for invitation in Invitation.all_tenants.filter(invited_by=user).select_related("tenant"):
            record(
                invitation.tenant,
                Action.INVITATION_REVOKED,
                actor=None,
                data={"identifier": invitation.identifier, "role": invitation.role, **why},
            )
            invitation.delete()
            count += 1
    return count


def invitations_for(user):
    """Invitations ``user`` can accept right now, across every tenant.

    Pending, unexpired, not declined, to an active tenant the user is not
    already in, from someone still entitled to send it. Deliberately
    cross-tenant (``all_tenants``): the user isn't in those tenants yet. Must
    run with no tenant active, or row-level security hides them.
    """
    already_in = Membership.objects.filter(user=user).values("tenant")
    return (
        Invitation.all_tenants.filter(
            invitee=user,
            expires_at__gt=timezone.now(),
            declined_at__isnull=True,
            tenant__is_active=True,
        )
        .exclude(tenant__in=already_in)
        .filter(_inviter_still_entitled())
        # An invitation by email counts only while that address is confirmed on the
        # account (also covers invitations matched before confirmation was required).
        .filter(
            ~Q(identifier__contains="@") | Q(invitee__verified_email__email__iexact=F("identifier"))
        )
        .select_related("tenant", "invited_by")
        .order_by("-created_at")
    )


def _own_invitation(user, invitation_id: int) -> Invitation:
    tenant_id = invitations_for(user).filter(pk=invitation_id).values("tenant_id").first()
    if tenant_id is None:
        raise NotFound("No such invitation, or it has expired.")
    # Locked, the tenant first as invite() and revoke() take them (or the two
    # could deadlock): one withdrawn or replaced meanwhile is gone once the lock
    # is ours, never accepted after the fact (as joining by link locks its link).
    Tenant.objects.select_for_update(no_key=True).filter(pk=tenant_id["tenant_id"]).first()
    invitation = (
        invitations_for(user).filter(pk=invitation_id).select_for_update(of=("self",)).first()
    )
    if invitation is None:
        raise NotFound("No such invitation, or it has expired.")
    return invitation


@transaction.atomic
def accept(user, invitation_id: int) -> Membership:
    invitation = _own_invitation(user, invitation_id)
    # Its seat was counted when it was sent, but the plan may have shrunk since.
    tenant_members = Membership.objects.filter(tenant=invitation.tenant)
    if not tenant_members.filter(user=user).exists():
        plans.enforce(invitation.tenant, "members", used=tenant_members.count)
    membership, _ = Membership.objects.get_or_create(
        user=user, tenant=invitation.tenant, defaults={"role": invitation.role}
    )
    record(
        invitation.tenant,
        Action.MEMBER_JOINED,
        actor=user,
        target=user,
        data={"role": membership.role},
    )
    # They're in, so every invitation of theirs here (by username and by email)
    # is spent and frees its seat, as joining by link does.
    Invitation.all_tenants.filter(tenant=invitation.tenant, invitee=user).delete()
    invitation.delete()
    return membership


@transaction.atomic
def decline(user, invitation_id: int) -> None:
    invitation = _own_invitation(user, invitation_id)
    invitation.declined_at = timezone.now()
    invitation.save(update_fields=["declined_at"])


@transaction.atomic
def change_role(actor: Membership, target: Membership, role: str) -> Membership:
    actor, target = _locked(actor, target)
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
    withdraw_unbacked_invitations(actor.tenant, target.user, actor=actor.user, role_changed=True)
    from notifications.services import notify

    notify(
        [target.user],
        "role_changed",
        tenant=actor.tenant,
        actor=actor.user,
        data={"from": previous, "to": role},
    )
    return target


@transaction.atomic
def remove_member(actor: Membership, target: Membership) -> None:
    actor, target = _locked(actor, target)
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
    withdraw_unbacked_invitations(actor.tenant, target.user, actor=actor.user, member_left=True)
