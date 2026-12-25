"""Django settings for tenantkit.

Everything environment-specific is read from environment variables so the same
settings module serves local development, docker compose and CI.
"""

import os
from datetime import timedelta
from pathlib import Path

import dj_database_url
from celery.schedules import crontab
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def env_list(name: str, default: str = "") -> list[str]:
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


def env_int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


DEBUG = env_bool("DJANGO_DEBUG", default=False)

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    if not DEBUG:
        raise ImproperlyConfigured("DJANGO_SECRET_KEY must be set when DJANGO_DEBUG is off.")
    SECRET_KEY = "insecure-development-key-do-not-use-in-production"

ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,.localhost")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework_simplejwt.token_blacklist",
    "drf_spectacular",
    "tenancy",
    "accounts",
    "projects",
    "audit",
    "apikeys",
    "webhooks",
    "idempotency",
    "notifications",
]

MIDDLEWARE = [
    "config.observability.RequestIdMiddleware",
    "apikeys.throttles.RateLimitHeadersMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "tenancy.middleware.TenantMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# PostgreSQL via DATABASE_URL; SQLite when it is not set.
DATABASES = {
    "default": dj_database_url.parse(
        os.environ.get("DATABASE_URL") or f"sqlite:///{BASE_DIR / 'db.sqlite3'}",
        conn_max_age=env_int("DB_CONN_MAX_AGE", 60),
    )
}

# On PostgreSQL, use the tenant-aware backend: it sets app.tenant_id for the
# row-level security policies (see tenancy/rls.py). TENANT_RLS=0 opts out.
TENANT_RLS = env_bool("TENANT_RLS", default=True)
if TENANT_RLS and DATABASES["default"]["ENGINE"] == "django.db.backends.postgresql":
    DATABASES["default"]["ENGINE"] = "tenancy.db.postgresql"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# --- Cache -----------------------------------------------------------------

# Throttling counters live in the cache, so every gunicorn worker must share
# one: use Redis in any multi-process deployment. The local-memory default is
# per process and only meant for development and tests.
CACHE_URL = os.environ.get("CACHE_URL", "")
CACHES = {
    "default": (
        {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": CACHE_URL}
        if CACHE_URL
        else {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}
    )
}

# --- Security (production) ---------------------------------------------------

# Behind a TLS-terminating proxy (nginx, a load balancer) that sets
# X-Forwarded-Proto. Only enable this if the proxy always overwrites the header.
if env_bool("DJANGO_BEHIND_TLS_PROXY"):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"

if not DEBUG:
    SESSION_COOKIE_SECURE = env_bool("DJANGO_SECURE_COOKIES", default=True)
    CSRF_COOKIE_SECURE = SESSION_COOKIE_SECURE
    SECURE_SSL_REDIRECT = env_bool("DJANGO_SSL_REDIRECT", default=False)
    # Start small; raise to a year (31536000) once HTTPS is known to work everywhere.
    SECURE_HSTS_SECONDS = env_int("DJANGO_HSTS_SECONDS", 0)
    SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool("DJANGO_HSTS_INCLUDE_SUBDOMAINS", default=False)
    SECURE_HSTS_PRELOAD = env_bool("DJANGO_HSTS_PRELOAD", default=False)

# --- Django REST Framework -------------------------------------------------

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "accounts.authentication.TenantJWTAuthentication",
        "apikeys.authentication.ApiKeyAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 50,
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    # Requests made with API keys are limited everywhere (apikeys.throttles); the
    # token endpoints and exports add their own limits (accounts.throttles).
    "DEFAULT_THROTTLE_CLASSES": ["apikeys.throttles.ApiKeyRateLimit"],
    "DEFAULT_THROTTLE_RATES": {
        "api_key": os.environ.get("THROTTLE_API_KEY", "600/min"),
        "api_tenant": os.environ.get("THROTTLE_API_TENANT", "3000/min"),
        "auth_ip": os.environ.get("THROTTLE_AUTH_IP", "30/min"),
        "auth_user_failures": os.environ.get("THROTTLE_AUTH_USER_FAILURES", "10/min"),
        "auth_refresh": os.environ.get("THROTTLE_AUTH_REFRESH", "300/min"),
        "join_ip": os.environ.get("THROTTLE_JOIN_IP", "120/min"),
        "unsubscribe_ip": os.environ.get("THROTTLE_UNSUBSCRIBE_IP", "600/min"),
        # Exports read a whole tenant (or account) at once.
        "export": os.environ.get("THROTTLE_EXPORT", "10/hour"),
        # The projects CSV: one tenant's projects, downloaded as people work.
        "project_export": os.environ.get("THROTTLE_PROJECT_EXPORT", "60/hour"),
        # Wrong two-factor codes, per username. Per day: someone who has the password
        # gets ~7,000 guesses a year, about a 2% chance against a 6-digit code.
        "two_factor_failures": os.environ.get("THROTTLE_TWO_FACTOR_FAILURES", "20/day"),
    },
    # How many reverse proxies sit in front of Django. 0 means "use REMOTE_ADDR",
    # which is the only safe default: X-Forwarded-For is client-controlled.
    "NUM_PROXIES": env_int("DJANGO_NUM_PROXIES", 0),
}
if DEBUG:
    REST_FRAMEWORK["DEFAULT_RENDERER_CLASSES"].append(
        "rest_framework.renderers.BrowsableAPIRenderer"
    )

SPECTACULAR_SETTINGS = {
    "TITLE": "tenantkit API",
    "DESCRIPTION": (
        "Multi-tenant SaaS starter. Sign in with `POST /api/auth/login/`, then send the "
        "access token as `Authorization: Bearer <token>` and the tenant slug as `X-Tenant`."
    ),
    "VERSION": "0.2.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    # Several models have a "status"; give each choice set its own schema name.
    "ENUM_NAME_OVERRIDES": {
        "ProjectStatusEnum": "projects.models.Project.Status",
        "DeliveryStatusEnum": "webhooks.models.Delivery.Status",
        "RoleEnum": "tenancy.models.Membership.Role",
        "InviteLinkRoleEnum": "tenancy.models.INVITE_LINK_ROLES",
    },
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=env_int("JWT_ACCESS_MINUTES", 15)),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=env_int("JWT_REFRESH_DAYS", 7)),
    "ROTATE_REFRESH_TOKENS": False,
    # Logout blacklists the refresh token (rest_framework_simplejwt.token_blacklist).
    "BLACKLIST_AFTER_ROTATION": True,
    "AUTH_HEADER_TYPES": ("Bearer",),
    "UPDATE_LAST_LOGIN": True,
}

# --- Tenancy ---------------------------------------------------------------

# Requests to "<slug>.<TENANT_BASE_DOMAIN>" resolve to the tenant <slug>.
TENANT_BASE_DOMAIN = os.environ.get("TENANT_BASE_DOMAIN", "localhost")
# Header that names the tenant explicitly (used by the SPA on a single domain).
TENANT_HEADER = "X-Tenant"
# Subdomains that never name a tenant.
TENANT_RESERVED_SLUGS = frozenset({"www", "api", "admin", "static", "app", "mail"})

# Days an invitation to join a tenant stays valid.
INVITATION_EXPIRY_DAYS = env_int("INVITATION_EXPIRY_DAYS", 14)

# Self-service sign-up (POST /api/auth/signup/). Turn off for invite-only products.
SIGNUP_ENABLED = env_bool("SIGNUP_ENABLED", default=True)

AUDIT_RETENTION_DAYS = env_int("AUDIT_RETENTION_DAYS", 365)
# Rows in one CSV download of the audit log (newest first).
AUDIT_EXPORT_MAX_ROWS = env_int("AUDIT_EXPORT_MAX_ROWS", 100_000)

# API keys a user may hold in one tenant.
API_KEYS_PER_USER = env_int("API_KEYS_PER_USER", 10)
API_KEY_EXPIRY_WARNING_DAYS = env_int("API_KEY_EXPIRY_WARNING_DAYS", 7)  # Warn this early.

# Plans (tenancy/plans.py): limits per tenant. A missing or None limit is
# unlimited. Edit these to match what you sell; Tenant.plan holds the name.
PLANS = {
    "free": {"label": "Free", "limits": {"members": 5, "projects": 50, "webhooks": 1}},
    "team": {"label": "Team", "limits": {"members": 50, "projects": 1000, "webhooks": 10}},
    "unlimited": {"label": "Unlimited", "limits": {}},
}
# The plan new tenants start on.
DEFAULT_PLAN = os.environ.get("DEFAULT_PLAN", "free")

# Outgoing webhooks (webhooks/). Endpoints must be public https URLs; the two
# ALLOW_ settings are for local development and tests, never production.
WEBHOOK_TIMEOUT = env_int("WEBHOOK_TIMEOUT", 5)
WEBHOOK_DISABLE_AFTER_FAILURES = env_int("WEBHOOK_DISABLE_AFTER_FAILURES", 30)
WEBHOOK_DELIVERY_RETENTION_DAYS = env_int("WEBHOOK_DELIVERY_RETENTION_DAYS", 30)
WEBHOOK_ALLOW_HTTP = env_bool("WEBHOOK_ALLOW_HTTP", default=False)
WEBHOOK_ALLOW_PRIVATE = env_bool("WEBHOOK_ALLOW_PRIVATE", default=False)

# Email the account owner (at a confirmed address) when its security changes:
# a sign-in from a new device, password, two-factor, recovery codes.
SECURITY_NOTICES = env_bool("SECURITY_NOTICES", True)

# The name authenticator apps show next to the code.
TWO_FACTOR_ISSUER = os.environ.get("TWO_FACTOR_ISSUER", "tenantkit")

# Days a closed tenant's data is kept (and can be reopened in the admin) before purging.
TENANT_PURGE_AFTER_DAYS = env_int("TENANT_PURGE_AFTER_DAYS", 30)

# --- Email -----------------------------------------------------------------

# Where links in emails point: the SPA's address on the main site.
APP_URL = os.environ.get("APP_URL", "http://localhost:5173")
# Where the API answers, for the few links that go straight to it (one-click
# unsubscribe). The same host as the SPA by default: nginx and Vite pass /api/ on.
API_URL = os.environ.get("API_URL", "") or APP_URL
# SMTP when EMAIL_HOST is set (docker compose uses Mailpit); otherwise mail is
# printed to the console, which is enough for development and tests.
# EMAIL_BACKEND overrides both (the end-to-end tests write mail to files).
# The environment variables keep their names; Django 6 takes them as MAILERS.
_MAIL_HOST = os.environ.get("EMAIL_HOST", "")
_MAIL_BACKEND = os.environ.get("EMAIL_BACKEND") or (
    "django.core.mail.backends.smtp.EmailBackend"
    if _MAIL_HOST
    else "django.core.mail.backends.console.EmailBackend"
)
_MAIL_PORT = env_int("EMAIL_PORT", 587)
# Each backend takes only its own options (an unknown one is an error).
_MAIL_OPTIONS = {
    "django.core.mail.backends.smtp.EmailBackend": {
        "host": _MAIL_HOST,
        "port": _MAIL_PORT,
        "username": os.environ.get("EMAIL_HOST_USER", ""),
        "password": os.environ.get("EMAIL_HOST_PASSWORD", ""),
        "use_tls": env_bool("EMAIL_USE_TLS", default=_MAIL_PORT == 587),
        "timeout": 10,
    },
    "django.core.mail.backends.filebased.EmailBackend": {
        "file_path": os.environ.get("EMAIL_FILE_PATH", str(BASE_DIR / "sent-mail")),
    },
}
MAILERS = {
    "default": {"BACKEND": _MAIL_BACKEND, "OPTIONS": _MAIL_OPTIONS.get(_MAIL_BACKEND, {})},
}
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "tenantkit <no-reply@localhost>")
# Password-reset links work for an hour; verification links for a week.
PASSWORD_RESET_TIMEOUT = env_int("PASSWORD_RESET_TIMEOUT", 3600)
EMAIL_VERIFICATION_MAX_AGE = env_int("EMAIL_VERIFICATION_MAX_AGE", 7 * 24 * 3600)
# Emailed sign-in links work once, for 15 minutes.
SIGN_IN_LINK_TIMEOUT = env_int("SIGN_IN_LINK_TIMEOUT", 15 * 60)

PROJECT_ARCHIVE_AFTER_DAYS = env_int("PROJECT_ARCHIVE_AFTER_DAYS", 30)
# In-app notifications older than this are deleted (daily).
NOTIFICATION_RETENTION_DAYS = env_int("NOTIFICATION_RETENTION_DAYS", 90)
# Days a deleted project stays in the trash, restorable, before it is purged.
PROJECT_TRASH_DAYS = env_int("PROJECT_TRASH_DAYS", 30)
# Most projects one CSV import may make.
PROJECT_IMPORT_MAX_ROWS = env_int("PROJECT_IMPORT_MAX_ROWS", 1000)
# How long a retry with the same Idempotency-Key gets the first answer back.
IDEMPOTENCY_KEY_TTL_HOURS = env_int("IDEMPOTENCY_KEY_TTL_HOURS", 24)
# A first try with no answer after this long is taken as dead, and a retry runs.
# Keep it above the slowest create.
IDEMPOTENCY_LEASE_SECONDS = env_int("IDEMPOTENCY_LEASE_SECONDS", 300)

# --- Celery ----------------------------------------------------------------

CELERY_BROKER_URL = os.environ.get("CELERY_BROKER_URL", "redis://localhost:6379/0")
CELERY_RESULT_BACKEND = os.environ.get("CELERY_RESULT_BACKEND", "redis://localhost:6379/1")
CELERY_TASK_ALWAYS_EAGER = env_bool("CELERY_TASK_ALWAYS_EAGER", default=False)
CELERY_TASK_EAGER_PROPAGATES = True
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_SERIALIZER = "json"
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TIMEZONE = TIME_ZONE
CELERY_BEAT_SCHEDULE = {
    "archive-stale-projects": {
        "task": "projects.tasks.archive_stale_projects",
        "schedule": crontab(hour=3, minute=0),
    },
    "remind-due-projects": {
        "task": "projects.tasks.remind_due_projects",
        "schedule": crontab(hour=7, minute=0),
    },
    "purge-trashed-projects": {
        "task": "projects.tasks.purge_trashed_projects",
        "schedule": crontab(hour=4, minute=45),
    },
    "purge-closed-tenants": {
        "task": "tenancy.tasks.purge_closed_tenants",
        "schedule": crontab(hour=4, minute=30),
    },
    "prune-audit-log": {
        "task": "audit.tasks.prune_audit_log",
        "schedule": crontab(hour=4, minute=0),
    },
    "retry-webhook-deliveries": {
        "task": "webhooks.tasks.retry_webhook_deliveries",
        "schedule": crontab(),  # Every minute.
    },
    "prune-webhook-deliveries": {
        "task": "webhooks.tasks.prune_webhook_deliveries",
        "schedule": crontab(hour=4, minute=15),
    },
    "prune-idempotency-keys": {
        "task": "idempotency.tasks.prune_idempotency_keys",
        "schedule": crontab(minute=20),  # Hourly.
    },
    "prune-notifications": {
        "task": "notifications.tasks.prune_notifications",
        "schedule": crontab(hour=4, minute=50),
    },
    "warn-expiring-api-keys": {
        "task": "apikeys.tasks.warn_expiring_api_keys",
        "schedule": crontab(hour=8, minute=10),
    },
    "onboard-stragglers": {
        "task": "tenancy.tasks.onboard_stragglers",
        "schedule": crontab(minute="*/10"),
    },
    "flush-expired-tokens": {
        "task": "accounts.tasks.flush_expired_tokens",
        "schedule": crontab(hour=3, minute=30),
    },
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"request_context": {"()": "config.observability.RequestContextFilter"}},
    "formatters": {
        "default": {
            "format": "%(asctime)s %(levelname)s %(name)s [req=%(request_id)s tenant=%(tenant)s] "
            "%(message)s",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "filters": ["request_context"],
            "formatter": "default",
        }
    },
    "root": {"handlers": ["console"], "level": os.environ.get("LOG_LEVEL", "INFO")},
}
