import logging
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.utils import timezone

from tenancy.context import tenant_context
from tenancy.models import Tenant

from .models import Project

logger = logging.getLogger(__name__)


@shared_task
def archive_stale_projects(days: int | None = None) -> dict[str, int]:
    """Periodic (Celery beat): archive projects that have been "done" for ``days`` days.

    Iterates tenant by tenant inside ``tenant_context`` so it uses the same
    scoped manager as the API instead of a cross-tenant bulk query.
    """
    days = settings.PROJECT_ARCHIVE_AFTER_DAYS if days is None else days
    now = timezone.now()
    cutoff = now - timedelta(days=days)
    archived: dict[str, int] = {}
    for tenant in Tenant.objects.filter(is_active=True).order_by("pk"):
        with tenant_context(tenant):
            count = Project.objects.filter(
                status=Project.Status.DONE, updated_at__lt=cutoff
            ).update(status=Project.Status.ARCHIVED, updated_at=now)
        if count:
            archived[tenant.slug] = count
    logger.info("Archived stale projects: %s", archived or "none")
    return archived
