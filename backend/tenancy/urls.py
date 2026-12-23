from django.urls import path
from rest_framework.routers import SimpleRouter

from .views import MemberViewSet, TenantListCreateView, TenantThemeView

router = SimpleRouter(trailing_slash=True, use_regex_path=False)
router.register("members", MemberViewSet, basename="member")

urlpatterns = [
    path("tenants/", TenantListCreateView.as_view(), name="tenant-list"),
    path("tenant/theme/", TenantThemeView.as_view(), name="tenant-theme"),
    *router.urls,
]
