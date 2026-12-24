from django.http import JsonResponse

from .resolution import TenantResolutionError, resolve_tenant


class TenantMiddleware:
    """Attach ``request.tenant`` (a Tenant or None) from the subdomain or X-Tenant header.

    This only *identifies* the tenant. Whether the caller may act inside it is
    decided later by the JWT authentication class, which checks the token's
    tenant claim and the user's membership.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        try:
            request.tenant = resolve_tenant(request)
        except TenantResolutionError as exc:
            return JsonResponse({"detail": str(exc), "code": exc.code}, status=exc.status)
        request.membership = None
        return self.get_response(request)
