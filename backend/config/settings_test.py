"""Test settings: SQLite unless DATABASE_URL is set (CI runs against PostgreSQL)."""

import os

os.environ.setdefault("DJANGO_DEBUG", "1")

from .settings import *  # noqa: F403

if not os.environ.get("DATABASE_URL"):
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}

PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

# Most tests aren't about plans; tests/test_plans.py sets them on purpose.
DEFAULT_PLAN = "unlimited"

CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True
CELERY_BROKER_URL = "memory://"
CELERY_RESULT_BACKEND = "cache+memory://"

ALLOWED_HOSTS = ["testserver", "localhost", ".localhost"]
TENANT_BASE_DOMAIN = "localhost"

# No collected static files in tests; skip WhiteNoise rather than warn on every request.
MIDDLEWARE = [m for m in MIDDLEWARE if not m.startswith("whitenoise.")]  # noqa: F405

# Generous limits so ordinary tests never hit them; tests/test_throttling.py
# lowers them on purpose. The cache is cleared before every test (conftest).
REST_FRAMEWORK = {
    **REST_FRAMEWORK,  # noqa: F405
    "DEFAULT_THROTTLE_RATES": {
        "api_key": "1000/min",
        "api_tenant": "1000/min",
        "auth_ip": "1000/min",
        "auth_user_failures": "1000/min",
        "auth_refresh": "1000/min",
        "join_ip": "1000/min",
        "unsubscribe_ip": "1000/min",
        "export": "1000/min",
        "project_export": "1000/min",
        "two_factor_failures": "1000/min",
    },
}
