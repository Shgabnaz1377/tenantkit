from django.urls import path
from rest_framework.routers import SimpleRouter

from .views import CommentViewSet, ProjectViewSet

router = SimpleRouter(trailing_slash=True, use_regex_path=False)
router.register("projects", ProjectViewSet, basename="project")

comments = CommentViewSet.as_view({"get": "list", "post": "create"})
comment = CommentViewSet.as_view({"patch": "partial_update", "delete": "destroy"})

urlpatterns = [
    *router.urls,
    path("projects/<int:project_pk>/comments/", comments, name="project-comments"),
    path("projects/<int:project_pk>/comments/<int:pk>/", comment, name="project-comment"),
]
