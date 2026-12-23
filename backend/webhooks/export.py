"""Tenant export section for webhooks (see tenancy/export.py). Never the secret."""

from .models import Endpoint


def tenant_section(sender, tenant, **kwargs):
    return "webhooks", [
        {
            "url": e.url,
            "description": e.description,
            "events": e.events,
            "is_active": e.is_active,
            "created_at": e.created_at.isoformat(),
        }
        for e in Endpoint.objects.all()
    ]
