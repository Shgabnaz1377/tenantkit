import logging

from celery import shared_task
from django.db import transaction
from django.utils import timezone

from .context import tenant_context
from .models import Tenant, TenantTheme
from .signals import tenant_onboarding

logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=3, default_retry_delay=10)
def onboard_tenant(self, tenant_id: int) -> dict:
    """Seed a new tenant's defaults. Idempotent: a second run is a no-op."""
    with transaction.atomic():
        tenant = Tenant.objects.select_for_update().get(pk=tenant_id)
        if tenant.onboarded_at is not None:
            return {"tenant": tenant.slug, "status": "already-onboarded"}

        TenantTheme.objects.get_or_create(tenant=tenant)
        with tenant_context(tenant):
            tenant_onboarding.send(sender=Tenant, tenant=tenant)

        tenant.onboarded_at = timezone.now()
        tenant.save(update_fields=["onboarded_at"])

    logger.info("Onboarded tenant %s", tenant.slug)
    return {"tenant": tenant.slug, "status": "onboarded"}
