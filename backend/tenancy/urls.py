from django.urls import path
from rest_framework.routers import SimpleRouter

from .views import (
    CloseTenantView,
    CurrentTenantView,
    ExportTenantView,
    InvitationViewSet,
    InviteLinkViewSet,
    JoinView,
    MemberViewSet,
    MyInvitationViewSet,
    PlanView,
    TenantListCreateView,
    TenantSecurityView,
    TenantThemeView,
)

router = SimpleRouter(trailing_slash=True, use_regex_path=False)
router.register("members", MemberViewSet, basename="member")
router.register("invitations", InvitationViewSet, basename="invitation")
router.register("invite-links", InviteLinkViewSet, basename="invite-link")
router.register("me/invitations", MyInvitationViewSet, basename="my-invitation")

urlpatterns = [
    path("tenants/", TenantListCreateView.as_view(), name="tenant-list"),
    path("tenant/theme/", TenantThemeView.as_view(), name="tenant-theme"),
    path("tenant/current/", CurrentTenantView.as_view(), name="tenant-current"),
    path("tenant/close/", CloseTenantView.as_view(), name="tenant-close"),
    path("tenant/export/", ExportTenantView.as_view(), name="tenant-export"),
    path("tenant/plan/", PlanView.as_view(), name="tenant-plan"),
    path("tenant/security/", TenantSecurityView.as_view(), name="tenant-security"),
    path("join/<str:token>/", JoinView.as_view(), name="join"),
    *router.urls,
]
