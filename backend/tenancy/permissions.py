from rest_framework.permissions import SAFE_METHODS, BasePermission


def get_membership(request):
    return getattr(request, "membership", None)


class IsTenantMember(BasePermission):
    """The authenticated user belongs to the tenant this request is scoped to."""

    message = "You are not a member of this tenant."

    def has_permission(self, request, view) -> bool:
        return bool(request.user and request.user.is_authenticated and get_membership(request))


class IsTenantAdmin(IsTenantMember):
    message = "Only tenant owners and admins can do this."

    def has_permission(self, request, view) -> bool:
        membership = get_membership(request)
        return super().has_permission(request, view) and membership.can_manage


class ReadOnlyOrTenantAdmin(BasePermission):
    """Anyone may read; only tenant owners/admins may write."""

    message = IsTenantAdmin.message

    def has_permission(self, request, view) -> bool:
        if request.method in SAFE_METHODS:
            return True
        return IsTenantAdmin().has_permission(request, view)
