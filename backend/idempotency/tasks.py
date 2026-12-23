import logging

from celery import shared_task

from .mixins import expired
from .models import IdempotencyKey

logger = logging.getLogger(__name__)


@shared_task
def prune_idempotency_keys() -> int:
    """Periodic (Celery beat): forget answered keys past ``IDEMPOTENCY_KEY_TTL_HOURS``
    and abandoned claims past ``IDEMPOTENCY_LEASE_SECONDS``."""
    deleted, _ = expired(IdempotencyKey.all_tenants.all()).delete()
    logger.info("Pruned %d idempotency keys", deleted)
    return deleted
