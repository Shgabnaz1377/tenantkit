"""Celery application. Configuration lives in Django settings under the CELERY_ prefix."""

import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

app = Celery("tenantkit")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
