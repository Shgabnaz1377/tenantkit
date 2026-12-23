"""Export sections for API keys (see tenancy/export.py). Never the hash."""

from .models import ApiKey


def _row(key):
    return {
        "name": key.name,
        "prefix": key.prefix,
        "read_only": key.read_only,
        "owner": key.user.get_username(),
        "created_at": key.created_at.isoformat(),
        "last_used_at": key.last_used_at.isoformat() if key.last_used_at else None,
        "expires_at": key.expires_at.isoformat() if key.expires_at else None,
    }


def tenant_section(sender, tenant, **kwargs):
    return "api_keys", [_row(k) for k in ApiKey.objects.select_related("user")]


def account_section(sender, user, tenant_ids, **kwargs):
    keys = ApiKey.all_tenants.filter(user=user, tenant_id__in=tenant_ids).select_related(
        "user", "tenant"
    )
    return "api_keys", [{"tenant": k.tenant.slug, **_row(k)} for k in keys]
