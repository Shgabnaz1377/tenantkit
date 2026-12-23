from rest_framework.routers import SimpleRouter

from .views import ProjectViewSet

router = SimpleRouter(trailing_slash=True, use_regex_path=False)
router.register("projects", ProjectViewSet, basename="project")

urlpatterns = router.urls
