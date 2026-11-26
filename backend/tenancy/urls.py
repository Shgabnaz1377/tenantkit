from django.urls import path

from .views import TenantListCreateView, TenantThemeView

urlpatterns = [
    path("tenants/", TenantListCreateView.as_view(), name="tenant-list"),
    path("tenant/theme/", TenantThemeView.as_view(), name="tenant-theme"),
]
