import logging
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.utils import timezone

from . import dispatch
from .models import Delivery

logger = logging.getLogger(__name__)


# Killed well before the lease runs out, in case a send hangs where no timeout reaches.
@shared_task(time_limit=int(dispatch.LEASE.total_seconds()) - 60)
def deliver_webhook(delivery_id: int, queued_until: str | None = None) -> str | None:
    """One attempt at one delivery. Failures are retried by the sweep below."""
    delivery = dispatch.attempt(delivery_id, queued_until)
    return delivery.status if delivery else None


@shared_task
def retry_webhook_deliveries() -> int:
    """Periodic (Celery beat, every minute): queue the deliveries that are due.

    Retries are driven from the database rather than Celery's countdowns, so
    they survive a lost broker and a restarted worker.
    """
    due, hold = dispatch.due_deliveries()
    for delivery_id in due:
        deliver_webhook.delay(delivery_id, hold)
    return len(due)


@shared_task
def prune_webhook_deliveries(days: int | None = None) -> int:
    """Periodic (Celery beat): delete finished deliveries past the retention period."""
    days = settings.WEBHOOK_DELIVERY_RETENTION_DAYS if days is None else days
    cutoff = timezone.now() - timedelta(days=days)
    old = Delivery.all_tenants.filter(created_at__lt=cutoff).exclude(status=Delivery.Status.PENDING)
    deleted, _ = old.delete()
    logger.info("Pruned %d webhook deliveries older than %d days", deleted, days)
    return deleted
