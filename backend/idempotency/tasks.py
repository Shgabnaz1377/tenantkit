import logging

from celery import shared_task
from django.utils import timezone

from .mixins import _ttl
from .models import IdempotencyKey

logger = logging.getLogger(__name__)


@shared_task
def prune_idempotency_keys() -> int:
    """Periodic (Celery beat): forget keys older than ``IDEMPOTENCY_KEY_TTL_HOURS``."""
    deleted, _ = IdempotencyKey.all_tenants.filter(created_at__lt=timezone.now() - _ttl()).delete()
    logger.info("Pruned %d idempotency keys", deleted)
    return deleted
