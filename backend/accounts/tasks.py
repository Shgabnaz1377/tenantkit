from celery import shared_task
from django.core.management import call_command


@shared_task
def flush_expired_tokens() -> None:
    """Periodic (Celery beat): drop expired rows from the token blacklist tables."""
    call_command("flushexpiredtokens")
