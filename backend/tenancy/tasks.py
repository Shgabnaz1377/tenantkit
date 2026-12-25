import logging
from datetime import timedelta

from celery import shared_task
from django.db import transaction
from django.utils import timezone

from .context import tenant_context
from .models import Tenant, TenantTheme
from .signals import tenant_onboarding

logger = logging.getLogger(__name__)


# Retried on any error (a database blip, a receiver failing): the work is undone
# with the transaction, and a tenant left unonboarded would say "onboarding…" forever.
@shared_task(bind=True, autoretry_for=(Exception,), max_retries=3, default_retry_delay=10)
def onboard_tenant(self, tenant_id: int) -> dict:
    """Seed a new tenant's defaults. Idempotent: a second run is a no-op."""
    with transaction.atomic():
        tenant = Tenant.objects.select_for_update(no_key=True).filter(pk=tenant_id).first()
        if tenant is None:  # Purged meanwhile: nothing to do, nothing to retry.
            return {"tenant": None, "status": "gone"}
        if tenant.onboarded_at is not None:
            return {"tenant": tenant.slug, "status": "already-onboarded"}
        if not tenant.is_active or tenant.closed_at is not None:
            # Closed or suspended since this was queued: no welcome project in it.
            # Reopened within the day, the sweep (onboard_stragglers) onboards it.
            return {"tenant": tenant.slug, "status": "inactive"}

        TenantTheme.objects.get_or_create(tenant=tenant)
        with tenant_context(tenant):
            tenant_onboarding.send(sender=Tenant, tenant=tenant)

        tenant.onboarded_at = timezone.now()
        tenant.save(update_fields=["onboarded_at"])

    logger.info("Onboarded tenant %s", tenant.slug)
    return {"tenant": tenant.slug, "status": "onboarded"}


@shared_task
def onboard_stragglers(minutes: int = 5) -> int:
    """Periodic (Celery beat): queue onboarding again for tenants still not
    onboarded ``minutes`` after they were made. Their task may never have been
    queued (the broker was down) or used up its retries; onboarding is idempotent.
    Returns how many were queued."""
    from accounts.emails import queue

    now = timezone.now()
    waiting = list(
        Tenant.objects.filter(
            onboarded_at__isnull=True,
            # Live ones only: no welcome project in a tenant closed or suspended
            # meanwhile. And for a day: one whose onboarding always fails isn't
            # retried for good (its errors are in the log by then).
            is_active=True,
            closed_at__isnull=True,
            created_at__lt=now - timedelta(minutes=minutes),
            created_at__gt=now - timedelta(days=1),
        ).values_list("pk", flat=True)
    )
    for tenant_id in waiting:
        queue(onboard_tenant, tenant_id)
    return len(waiting)


@shared_task
def send_invitation_email(invitation_id: int) -> bool:
    """Tell the invited person, at their verified address. Runs with no tenant
    active: the invitation is read across tenants on purpose."""
    from accounts.emails import (
        app_link,
        first_in_cooldown,
        is_verified,
        one_line,
        send_in_cooldown,
    )

    from .members import _inviter_still_entitled
    from .models import Invitation

    invitation = (
        Invitation.all_tenants.select_related("tenant", "invitee", "invited_by")
        .filter(pk=invitation_id, declined_at__isnull=True, expires_at__gt=timezone.now())
        .filter(_inviter_still_entitled())  # Demoted since it was queued, say.
        .first()
    )
    invitee = invitation.invitee if invitation else None
    if invitee is None or not invitee.is_active or not is_verified(invitee):
        return False
    from accounts.models import VerifiedEmail

    if (
        "@" in invitation.identifier
        and not VerifiedEmail.objects.filter(
            user=invitee, email__iexact=invitation.identifier
        ).exists()
    ):
        return False  # Moved to another address since: it isn't theirs to accept.
    if not invitation.tenant.is_active:  # Closed or suspended since it was queued.
        return False
    # One notice per person and tenant an hour, however often they are re-invited.
    if not first_in_cooldown("invitation", f"{invitee.pk}_{invitation.tenant_id}", 3600):
        return False
    context = {
        "user": invitee,
        "inviter": invitation.invited_by.username if invitation.invited_by else "Someone",
        "tenant": one_line(invitation.tenant.name),  # It goes into the subject.
        "role": invitation.get_role_display().lower(),
        "expires_at": invitation.expires_at,
        "link": app_link("/tenants"),
    }
    send_in_cooldown(
        "invitation", f"{invitee.pk}_{invitation.tenant_id}", invitee.email, "invitation", context
    )
    return True


@shared_task
def purge_closed_tenants() -> int:
    """Periodic (Celery beat): delete tenants closed more than TENANT_PURGE_AFTER_DAYS ago."""
    from .lifecycle import purge_closed_tenants as purge

    purged = purge()
    logger.info("Purged %d closed tenants", purged)
    return purged
