"""System checks for the row-level security setup (run with ``check --database default``)."""

from django.apps import apps
from django.core.checks import Error, Tags, Warning, register
from django.db import connections


def tenant_scoped_tables() -> list[str]:
    from .models import TenantScopedModel

    return sorted(
        model._meta.db_table
        for model in apps.get_models()
        if issubclass(model, TenantScopedModel) and not model._meta.proxy
    )


@register(Tags.database)
def check_row_level_security(app_configs=None, databases=None, **kwargs):
    errors = []
    for alias in databases or []:
        connection = connections[alias]
        if connection.vendor != "postgresql" or not connection.settings_dict["ENGINE"].startswith(
            "tenancy."
        ):
            continue
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user"
            )
            (bypasses,) = cursor.fetchone()
            # Tables that don't exist yet (migrations pending) are not reported.
            cursor.execute(
                "SELECT relname FROM pg_class "
                "WHERE relname = ANY(%s) AND relkind = 'r' AND NOT relrowsecurity",
                [tenant_scoped_tables()],
            )
            unprotected = sorted(row[0] for row in cursor.fetchall())
        if bypasses:
            # An error, not a warning: the start-up check must stop the app rather
            # than run with the isolation it promises silently switched off.
            errors.append(
                Error(
                    f"Database '{alias}' is used by a superuser or BYPASSRLS role, so "
                    "PostgreSQL ignores the tenant row-level security policies.",
                    hint=(
                        "Connect as an ordinary role (README: 'Upgrading an existing "
                        "database'), or set TENANT_RLS=0 to run without row-level security."
                    ),
                    id="tenancy.E001",
                )
            )
        for table in unprotected:
            errors.append(
                Warning(
                    f"Tenant-scoped table '{table}' has no row-level security.",
                    hint="Add tenancy.rls.EnableRowLevelSecurity('<table>') in a migration.",
                    id="tenancy.W002",
                )
            )
    return errors


@register()
def check_plans(app_configs=None, **kwargs):
    import os

    from django.conf import settings

    from .plans import COUNTERS

    errors = []
    if "WEBHOOKS_PER_TENANT" in os.environ:
        errors.append(
            Warning(
                "WEBHOOKS_PER_TENANT is no longer used: webhooks are limited by plan.",
                hint='Set the "webhooks" limit in PLANS instead.',
                id="tenancy.W010",
            )
        )
    if settings.DEFAULT_PLAN not in settings.PLANS:
        errors.append(
            Error(
                f"DEFAULT_PLAN {settings.DEFAULT_PLAN!r} is not one of PLANS.",
                id="tenancy.E010",
            )
        )
    for name, plan in settings.PLANS.items():
        unknown = set(plan.get("limits", {})) - set(COUNTERS)
        if unknown:
            errors.append(
                Error(
                    f"Plan {name!r} limits unknown resources: {', '.join(sorted(unknown))}.",
                    hint=f"Known: {', '.join(COUNTERS)}.",
                    id="tenancy.E011",
                )
            )
    return errors
