"""Telling people before their API keys stop working."""

from __future__ import annotations

import logging
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import ApiKey

logger = logging.getLogger(__name__)


@shared_task
def warn_expiring_api_keys() -> int:
    """Daily (Celery beat): tell each key's owner, in their Notifications and by
    email, that it expires within ``API_KEY_EXPIRY_WARNING_DAYS``. Once per key.
    Returns how many were warned."""
    from accounts.emails import queue
    from notifications.models import Notification
    from notifications.services import notify

    now = timezone.now()
    expiring = (
        ApiKey.all_tenants.filter(
            tenant__is_active=True,
            user__is_active=True,
            expires_at__gt=now,
            expires_at__lte=now + timedelta(days=settings.API_KEY_EXPIRY_WARNING_DAYS),
            expiry_warned_at__isnull=True,
        )
        .select_related("tenant", "user")
        .order_by("pk")
    )
    warned = 0
    for key in expiring:
        try:
            with transaction.atomic():
                # Claimed first, so two runs at once never warn about it twice.
                if not ApiKey.all_tenants.filter(pk=key.pk, expiry_warned_at__isnull=True).update(
                    expiry_warned_at=now
                ):
                    continue  # Another run got it.
                notify(
                    [key.user],
                    Notification.Kind.API_KEY_EXPIRING,
                    tenant=key.tenant,
                    api_key=key,
                )
                queue(send_expiry_warning_email, key.pk)
        except Exception:
            # One bad key mustn't hold up everyone else's warnings; it is not
            # marked, so the next run tries it again.
            logger.exception("Could not warn about API key %s", key.pk)
            continue
        warned += 1
    return warned


@shared_task(bind=True, max_retries=3, default_retry_delay=600)
def send_expiry_warning_email(self, key_id: int) -> bool:
    """Mail the owner that their key expires soon. Checked again here: the key may
    have been revoked, or the address changed, since. Returns whether it was sent."""
    from accounts.emails import app_link, is_verified, one_line, send_template_mail

    key = ApiKey.all_tenants.select_related("tenant", "user").filter(pk=key_id).first()
    if key is None or key.expires_at is None or key.expires_at <= timezone.now():
        return False
    if not key.tenant.is_active:  # Closed or suspended since it was queued.
        return False
    user = key.user
    if not user.is_active or not user.email or not is_verified(user):
        return False
    context = {
        "user": user,
        "name": one_line(key.name),
        "prefix": key.prefix,
        "tenant": one_line(key.tenant.name),
        "expires": key.expires_at.strftime("%Y-%m-%d %H:%M UTC"),
        "link": app_link("/api-keys", tenant=key.tenant.slug),
    }
    try:
        send_template_mail(user.email, "api_key_expiring", context)
    except Exception as exc:
        # The key is already marked: retry, or the owner never hears.
        logger.exception("Could not mail the expiry warning for API key %s", key_id)
        raise self.retry(exc=exc) from exc
    return True
