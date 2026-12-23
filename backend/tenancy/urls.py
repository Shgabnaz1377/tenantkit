from django.urls import path
from rest_framework.routers import SimpleRouter

from .views import (
    CurrentTenantView,
    InvitationViewSet,
    MemberViewSet,
    MyInvitationViewSet,
    TenantListCreateView,
    TenantThemeView,
)

router = SimpleRouter(trailing_slash=True, use_regex_path=False)
router.register("members", MemberViewSet, basename="member")
router.register("invitations", InvitationViewSet, basename="invitation")
router.register("me/invitations", MyInvitationViewSet, basename="my-invitation")

urlpatterns = [
    path("tenants/", TenantListCreateView.as_view(), name="tenant-list"),
    path("tenant/theme/", TenantThemeView.as_view(), name="tenant-theme"),
    path("tenant/current/", CurrentTenantView.as_view(), name="tenant-current"),
    *router.urls,
]
