from rest_framework.permissions import IsAuthenticated

from .context import activate, deactivate
from .permissions import IsTenantMember


class TenantScopedViewMixin:
    """Run a DRF view with the request's tenant active.

    DRF authenticates lazily inside ``initial()``, so that is the first point
    where the tenant is final (middleware + token claim + membership). The
    tenant is activated there and reset in ``finalize_response()``, which DRF
    calls on every path, including exceptions.
    """

    permission_classes = [IsAuthenticated, IsTenantMember]

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        self._tenant_token = activate(request.tenant)

    def finalize_response(self, request, response, *args, **kwargs):
        token = getattr(self, "_tenant_token", None)
        if token is not None:
            deactivate(token)
            self._tenant_token = None
        return super().finalize_response(request, response, *args, **kwargs)
