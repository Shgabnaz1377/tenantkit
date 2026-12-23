import logging
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.utils import timezone

from .models import AuditEvent

logger = logging.getLogger(__name__)


@shared_task
def prune_audit_log(days: int | None = None) -> int:
    """Periodic (Celery beat): delete audit events older than the retention period."""
    days = settings.AUDIT_RETENTION_DAYS if days is None else days
    cutoff = timezone.now() - timedelta(days=days)
    # Deliberately cross-tenant: retention is one rule for everyone.
    deleted, _ = AuditEvent.all_tenants.filter(created_at__lt=cutoff).delete()
    logger.info("Pruned %d audit events older than %d days", deleted, days)
    return deleted
