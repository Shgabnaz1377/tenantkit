from django.conf import settings
from django.db import transaction
from django.utils import timezone
from drf_spectacular.utils import (
    OpenApiParameter,
    OpenApiResponse,
    extend_schema,
    extend_schema_view,
)
from rest_framework import filters, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import BasePermission
from rest_framework.response import Response

from audit.log import Action, record
from tenancy import plans
from tenancy.mixins import TenantScopedViewMixin

from .models import Project
from .serializers import ProjectSerializer, RestoreSerializer, TrashedProjectSerializer

# These see only projects in the trash; every other action sees only live ones.
TRASH_ACTIONS = {"trash", "restore", "purge"}


class CanDeleteProject(BasePermission):
    message = "Only the project owner or a tenant admin can delete or restore a project."

    def has_object_permission(self, request, view, obj) -> bool:
        if request.method != "DELETE" and view.action not in ("restore", "purge"):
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
        trashed = self.action in TRASH_ACTIONS
        queryset = Project.objects.select_related("owner").filter(deleted_at__isnull=not trashed)
        if trashed:
            return queryset.select_related("deleted_by").order_by("-deleted_at", "-id")
        status = self.request.query_params.get("status")
        if status in Project.Status.values:
            queryset = queryset.filter(status=status)
        return queryset

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        # The plan check takes the tenant lock before the serializer checks the
        # name, so two requests can't both pass it with the same name.
        plans.enforce(request.tenant, "projects")
        return super().create(request, *args, **kwargs)

    def perform_create(self, serializer):
        # The tenant comes from the active context, never from the request body.
        project = serializer.save(owner=self.request.user)
        record(project.tenant, Action.PROJECT_CREATED, actor=self.request.user, target=project)

    @extend_schema(
        description=f"Move the project to the trash. It can be restored for "
        f"{settings.PROJECT_TRASH_DAYS} days, then it is deleted for good."
    )
    def destroy(self, request, *args, **kwargs):
        return super().destroy(request, *args, **kwargs)

    @transaction.atomic
    def perform_destroy(self, instance):
        instance.deleted_at = timezone.now()
        instance.deleted_by = self.request.user
        instance.save(update_fields=["deleted_at", "deleted_by", "updated_at"])
        record(
            instance.tenant,
            Action.PROJECT_TRASHED,
            actor=self.request.user,
            target=instance,
            data={"name": instance.name, "status": instance.status},
        )

    @extend_schema(responses={200: TrashedProjectSerializer(many=True)})
    @action(detail=False, methods=["get"], serializer_class=TrashedProjectSerializer)
    def trash(self, request):
        """Projects in the trash, most recently deleted first."""
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        return self.get_paginated_response(TrashedProjectSerializer(page, many=True).data)

    @extend_schema(
        request=RestoreSerializer,
        responses={
            200: ProjectSerializer,
            409: OpenApiResponse(description="A live project already has this name."),
        },
    )
    @action(detail=True, methods=["post"])
    @transaction.atomic
    def restore(self, request, pk=None):
        """Take the project out of the trash, optionally under a new ``name``.
        The project owner or a tenant admin."""
        project = self.get_object()
        # Takes the tenant lock first, so the name check below can't race a create.
        plans.enforce(request.tenant, "projects")
        body = RestoreSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        name = body.validated_data.get("name") or project.name
        if Project.objects.filter(name__iexact=name, deleted_at__isnull=True).exists():
            return Response(
                {
                    "detail": f"There is already a project called “{name}”. "
                    "Restore this one under another name.",
                    "code": "name_taken",
                    "name": name,
                },
                status=status.HTTP_409_CONFLICT,
            )
        project.name = name
        project.deleted_at = None
        project.deleted_by = None
        project.save(update_fields=["name", "deleted_at", "deleted_by", "updated_at"])
        record(request.tenant, Action.PROJECT_RESTORED, actor=request.user, target=project)
        return Response(ProjectSerializer(project).data)

    @extend_schema(request=None, responses={204: None})
    @action(detail=True, methods=["post"])
    @transaction.atomic
    def purge(self, request, pk=None):
        """Delete a trashed project for good, now. The project owner or a tenant admin."""
        project = self.get_object()
        record(
            request.tenant,
            Action.PROJECT_DELETED,
            actor=request.user,
            target=project,
            data={"name": project.name, "status": project.status},
        )
        project.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
