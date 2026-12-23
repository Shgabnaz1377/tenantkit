"""Export sections for the audit log (see tenancy/export.py)."""

from .models import AuditEvent
from .serializers import AuditEventSerializer


def tenant_section(sender, tenant, **kwargs):
    """``tenant_export`` receiver: the tenant's whole log, oldest first."""
    events = AuditEvent.objects.order_by("created_at", "id")
    return "audit_log", AuditEventSerializer(events.iterator(), many=True).data


def account_section(sender, user, tenant_ids, **kwargs):
    """``account_export`` receiver: what this user did, in their tenants."""
    events = (
        AuditEvent.all_tenants.filter(actor=user, tenant_id__in=tenant_ids)
        .select_related("tenant")
        .order_by("created_at", "id")
    )
    return "activity", [
        {"tenant": event.tenant.slug, **AuditEventSerializer(event).data} for event in events
    ]
