from rest_framework import viewsets
from rest_framework.permissions import BasePermission

from tenancy.mixins import TenantScopedViewMixin

from .models import Project
from .serializers import ProjectSerializer


class CanDeleteProject(BasePermission):
    message = "Only the project owner or a tenant admin can delete a project."

    def has_object_permission(self, request, view, obj) -> bool:
        if request.method != "DELETE":
            return True
        return obj.owner_id == request.user.pk or request.membership.can_manage


class ProjectViewSet(TenantScopedViewMixin, viewsets.ModelViewSet):
    """CRUD on the current tenant's projects.

    No class-level ``queryset``: ``Project.objects`` refuses to run without an
    active tenant, which only exists once a request is being handled.
    """

    serializer_class = ProjectSerializer
    permission_classes = [*TenantScopedViewMixin.permission_classes, CanDeleteProject]

    def get_queryset(self):
        queryset = Project.objects.select_related("owner")
        status = self.request.query_params.get("status")
        if status in Project.Status.values:
            queryset = queryset.filter(status=status)
        return queryset

    def perform_create(self, serializer):
        # The tenant comes from the active context, never from the request body.
        serializer.save(owner=self.request.user)
