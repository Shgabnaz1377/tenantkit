from rest_framework.routers import SimpleRouter

from .views import EndpointViewSet

router = SimpleRouter(trailing_slash=True, use_regex_path=False)
router.register("webhooks", EndpointViewSet, basename="webhook")

urlpatterns = router.urls
