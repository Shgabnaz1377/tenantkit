from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.utils import timezone


@shared_task
def prune_notifications() -> int:
    """Daily (Celery beat): drop notifications older than NOTIFICATION_RETENTION_DAYS."""
    from .models import Notification

    cutoff = timezone.now() - timedelta(days=settings.NOTIFICATION_RETENTION_DAYS)
    deleted, _ = Notification.objects.filter(created_at__lt=cutoff).delete()
    return deleted
