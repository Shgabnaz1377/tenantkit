from django.db import transaction
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import filters, viewsets
from rest_framework.permissions import BasePermission

from audit.log import Action, record
from tenancy import plans
from tenancy.mixins import TenantScopedViewMixin

from .models import Project
from .serializers import ProjectSerializer


class CanDeleteProject(BasePermission):
    message = "Only the project owner or a tenant admin can delete a project."

    def has_object_permission(self, request, view, obj) -> bool:
        if request.method != "DELETE":
            return True
        return obj.owner_id == request.user.pk or request.membership.can_manage


@extend_schema_view(
    list=extend_schema(
        parameters=[
            OpenApiParameter(
                "status", enum=Project.Status.values, description="Only projects in this status."
            )
        ]
    )
)
class ProjectViewSet(TenantScopedViewMixin, viewsets.ModelViewSet):
    """CRUD on the current tenant's projects.

    No class-level ``queryset``: ``Project.objects`` refuses to run without an
    active tenant, which only exists once a request is being handled.
    """

    serializer_class = ProjectSerializer
    lookup_value_converter = "int"
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["name", "description"]
    ordering_fields = ["name", "created_at", "updated_at", "status"]
    permission_classes = [*TenantScopedViewMixin.permission_classes, CanDeleteProject]
    allow_api_keys = True

    def get_queryset(self):
        queryset = Project.objects.select_related("owner")
        status = self.request.query_params.get("status")
        if status in Project.Status.values:
            queryset = queryset.filter(status=status)
        return queryset

    @transaction.atomic
    def perform_create(self, serializer):
        # The tenant comes from the active context, never from the request body.
        plans.enforce(self.request.tenant, "projects")
        project = serializer.save(owner=self.request.user)
        record(project.tenant, Action.PROJECT_CREATED, actor=self.request.user, target=project)

    @transaction.atomic
    def perform_destroy(self, instance):
        record(
            instance.tenant,
            Action.PROJECT_DELETED,
            actor=self.request.user,
            target=instance,
            data={"name": instance.name, "status": instance.status},
        )
        instance.delete()
