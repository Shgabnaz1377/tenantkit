from rest_framework.permissions import IsAuthenticated

from .context import activate, deactivate
from .permissions import IsTenantMember


class TenantScopedViewMixin:
    """Run a DRF view with the request's tenant active.

    DRF authenticates lazily inside ``initial()``, so that is the first point
    where the tenant is final (middleware + token claim + membership). The
    tenant is activated there and reset in ``finalize_response()``, which DRF
    calls for every answer, including handled exceptions. ``dispatch()`` resets
    it too, for an exception DRF lets through (a crash).
    """

    permission_classes = [IsAuthenticated, IsTenantMember]

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        self._tenant_token = activate(request.tenant)

    def _leave_tenant(self) -> None:
        token = getattr(self, "_tenant_token", None)
        if token is not None:
            deactivate(token)
            self._tenant_token = None

    def finalize_response(self, request, response, *args, **kwargs):
        self._leave_tenant()
        return super().finalize_response(request, response, *args, **kwargs)

    def dispatch(self, request, *args, **kwargs):
        try:
            return super().dispatch(request, *args, **kwargs)
        finally:
            # An exception DRF doesn't handle (a crash, a 500) skips finalize_response.
            # Without this the tenant would stay active for the thread's next request.
            self._leave_tenant()
