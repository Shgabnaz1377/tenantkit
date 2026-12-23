import logging
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.db.models import F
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
                status=Project.Status.DONE, updated_at__lt=cutoff, deleted_at__isnull=True
            ).update(
                status=Project.Status.ARCHIVED,
                updated_at=now,
                # A bulk update skips Project.save(), so bump the ETag here too.
                version=F("version") + 1,
            )
        if count:
            archived[tenant.slug] = count
    logger.info("Archived stale projects: %s", archived or "none")
    return archived


@shared_task
def purge_trashed_projects(days: int | None = None) -> dict[str, int]:
    """Periodic (Celery beat): delete projects that have been in the trash for ``days``.

    Each one is logged as ``project.deleted`` (by no one) in its tenant first.
    """
    from audit.log import Action, record

    days = settings.PROJECT_TRASH_DAYS if days is None else days
    cutoff = timezone.now() - timedelta(days=days)
    purged: dict[str, int] = {}
    for tenant in Tenant.objects.order_by("pk"):
        try:
            with tenant_context(tenant), transaction.atomic():
                old = list(Project.objects.filter(deleted_at__lt=cutoff))
                for project in old:
                    record(
                        tenant,
                        Action.PROJECT_DELETED,
                        target=project,
                        data={"name": project.name, "status": project.status, "from_trash": True},
                    )
                    project.delete()
        except Exception:
            # One tenant's trouble mustn't keep every other tenant's trash past its date.
            logger.exception("Could not purge the trash of tenant %s", tenant.slug)
            continue
        if old:
            purged[tenant.slug] = len(old)
    logger.info("Purged trashed projects: %s", purged or "none")
    return purged
