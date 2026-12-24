"""Work out which tenant an HTTP request is for: subdomain or X-Tenant header."""

from __future__ import annotations

from django.conf import settings
from django.http import HttpRequest

from .models import Tenant


class TenantResolutionError(Exception):
    def __init__(self, message: str, status: int, code: str = "tenant_mismatch") -> None:
        super().__init__(message)
        self.status = status
        self.code = code


def slug_from_host(host: str, base_domain: str) -> str | None:
    """Return the tenant slug in ``<slug>.<base_domain>``, or None.

    Only a single label directly under the base domain counts, and reserved
    labels (www, api, ...) never name a tenant.
    """
    hostname = host.rsplit(":", 1)[0] if not host.endswith("]") else host
    hostname = hostname.lower().rstrip(".")
    base = base_domain.lower().strip(".")
    if not base or not hostname.endswith("." + base):
        return None
    label = hostname[: -(len(base) + 1)]
    if not label or "." in label or label in settings.TENANT_RESERVED_SLUGS:
        return None
    return label


def resolve_tenant(request: HttpRequest) -> Tenant | None:
    header_slug = request.headers.get(settings.TENANT_HEADER, "").strip().lower() or None
    host_slug = slug_from_host(request.get_host(), settings.TENANT_BASE_DOMAIN)

    if header_slug and host_slug and header_slug != host_slug:
        raise TenantResolutionError(
            f"{settings.TENANT_HEADER} header '{header_slug}' contradicts subdomain '{host_slug}'.",
            status=400,
        )
    slug = header_slug or host_slug
    if slug is None:
        return None
    tenant = Tenant.objects.filter(slug=slug, is_active=True).first()
    if tenant is None:
        raise TenantResolutionError(f"Unknown tenant '{slug}'.", status=404, code="unknown_tenant")
    return tenant
