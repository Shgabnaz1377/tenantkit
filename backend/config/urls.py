from django.contrib import admin
from django.db import connection
from django.http import JsonResponse
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView


def health(_request):
    """Liveness: the process is up and serving requests."""
    return JsonResponse({"status": "ok"})


def ready(_request):
    """Readiness: the database answers. Load balancers should route on this one."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except Exception:
        return JsonResponse({"status": "unavailable", "database": "down"}, status=503)
    return JsonResponse({"status": "ok", "database": "ok"})


urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/health/", health, name="health"),
    path("api/health/ready/", ready, name="ready"),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="docs"),
    path("api/auth/", include("accounts.urls")),
    path("api/", include("tenancy.urls")),
    path("api/", include("projects.urls")),
    path("api/", include("audit.urls")),
    path("api/", include("apikeys.urls")),
    path("api/", include("webhooks.urls")),
    path("api/", include("notifications.urls")),
]
