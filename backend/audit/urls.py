from rest_framework.routers import SimpleRouter

from .views import AuditEventViewSet

router = SimpleRouter(trailing_slash=True, use_regex_path=False)
router.register("audit", AuditEventViewSet, basename="audit")

urlpatterns = router.urls
