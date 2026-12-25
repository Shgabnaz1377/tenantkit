from collections import Counter
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Exists, F, OuterRef, Q
from django.db.models.functions import Lower
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import (
    OpenApiParameter,
    OpenApiResponse,
    extend_schema,
    extend_schema_view,
)
from rest_framework import filters, mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import BasePermission
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle

from apikeys.throttles import API_KEY_THROTTLES
from audit.log import Action, record
from audit.models import AuditEvent
from audit.serializers import AuditEventSerializer
from config.pagination import (
    NewestFirstCursorPagination,
    OldestFirstCursorPagination,
    RecentlyDeletedCursorPagination,
)
from idempotency.mixins import IdempotentMixin
from tenancy import plans
from tenancy.mixins import TenantScopedViewMixin
from tenancy.models import Membership, Tenant

from . import csv_export, history, importer, mentions, ownership, preconditions
from .models import Comment, Project
from .names import fold, live_named
from .serializers import (
    BulkResultSerializer,
    BulkSerializer,
    CommentSerializer,
    ImportResultSerializer,
    ImportSerializer,
    OwnerSerializer,
    ProjectSerializer,
    RestoreSerializer,
    TrashedProjectSerializer,
)


def lock_tenant(tenant: Tenant) -> None:
    """Hold the tenant row until the transaction ends. Every path that checks
    project names and then writes one takes it first, so two of them can't
    both pass the check with the same name (and fail on the constraint).

    No key update, as every tenant lock here: it still makes those paths take
    turns, but doesn't block rows that merely point at the tenant (an audit
    event, a comment). A plain FOR UPDATE would, so a write that locked a
    project and then logged could deadlock with a rename holding the tenant."""
    Tenant.objects.select_for_update(no_key=True).filter(pk=tenant.pk).first()


# These see only projects in the trash; every other action sees only live ones.
TRASH_ACTIONS = {"trash", "restore", "purge"}
DUE_FILTERS = {"overdue", "soon"}
EXPORT_FILTERS = ("status", "owner", "due", "search", "ordering")


class StableOrdering(filters.OrderingFilter):
    """Ordering that pages reliably: ties (same status, same date, no date) are
    broken by id, and projects without a due date come last either way."""

    def filter_queryset(self, request, queryset, view):
        ordering = self.get_ordering(request, queryset, view)
        if not ordering:
            return queryset  # The model's own order.
        terms = []
        for term in ordering:
            name = term.lstrip("-")
            if name in NULLABLE_ORDERING:
                field = F(name)
                terms.append(
                    field.desc(nulls_last=True)
                    if term.startswith("-")
                    else field.asc(nulls_last=True)
                )
            else:
                terms.append(term)
        if not any(t.lstrip("-") in ("id", "pk") for t in ordering):
            terms.append("-id")
        return queryset.order_by(*terms)


NULLABLE_ORDERING = {"due_on"}
# Writes to one project: its row is locked while If-Match is checked and the write made.
WRITE_ACTIONS = {"update", "partial_update", "destroy", "change_owner"}
# Also locked (no If-Match): two at once must not both act on the same trashed project.
LOCKED_ACTIONS = WRITE_ACTIONS | {"restore", "purge"}
# The list's ?status=, ?owner= and ?due= narrow these; a single project ignores them.
FILTERED_ACTIONS = {"list", "export_csv"}
# Answers that carry one project, and so its ETag.
ETAG_ACTIONS = {
    "retrieve",
    "create",
    "update",
    "partial_update",
    "restore",
    "change_owner",
    "duplicate",
}

IF_MATCH = OpenApiParameter(
    "If-Match",
    location=OpenApiParameter.HEADER,
    required=False,
    description="The project's ETag as you last saw it. If it has changed since, "
    "nothing is written and the answer is 412 with the current project.",
)
IDEMPOTENCY_KEY = OpenApiParameter(
    "Idempotency-Key",
    location=OpenApiParameter.HEADER,
    required=False,
    description="Any unique string per request. A retry with the same key gets the "
    "first answer back (Idempotent-Replayed: true) instead of doing it twice.",
)
STALE = OpenApiResponse(description="If-Match didn't match: the project changed since.")


class CanDeleteProject(BasePermission):
    message = "Only the project owner or a tenant admin can delete or restore a project."

    def has_object_permission(self, request, view, obj) -> bool:
        if request.method != "DELETE" and view.action not in ("restore", "purge"):
            return True
        return obj.owner_id == request.user.pk or request.membership.can_manage


class _ProjectExportThrottle(SimpleRateThrottle):
    """Per user, across tenants and API keys (like the "export" scope)."""

    scope = "project_export"

    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": request.user.pk}


@extend_schema_view(
    list=extend_schema(
        parameters=[
            OpenApiParameter(
                "status", enum=Project.Status.values, description="Only projects in this status."
            ),
            OpenApiParameter("owner", str, description="Only projects this username owns."),
            OpenApiParameter(
                "due",
                enum=sorted(DUE_FILTERS),
                description=(
                    "Active projects with a due date: past it (overdue), or due today or in "
                    "the next six days (soon)."
                ),
            ),
        ]
    ),
    retrieve=extend_schema(
        parameters=[
            OpenApiParameter(
                "If-None-Match",
                location=OpenApiParameter.HEADER,
                required=False,
                description="An ETag you have; 304 with no body if it is still current.",
            )
        ],
        responses={200: ProjectSerializer, 304: OpenApiResponse(description="Not modified.")},
    ),
    create=extend_schema(parameters=[IDEMPOTENCY_KEY]),
    update=extend_schema(parameters=[IF_MATCH], responses={200: ProjectSerializer, 412: STALE}),
    partial_update=extend_schema(
        parameters=[IF_MATCH], responses={200: ProjectSerializer, 412: STALE}
    ),
)
class ProjectViewSet(IdempotentMixin, TenantScopedViewMixin, viewsets.ModelViewSet):
    """CRUD on the current tenant's projects.

    No class-level ``queryset``: ``Project.objects`` refuses to run without an
    active tenant, which only exists once a request is being handled.
    """

    serializer_class = ProjectSerializer
    lookup_value_converter = "int"
    filter_backends = [filters.SearchFilter, StableOrdering]
    search_fields = ["name", "description"]
    ordering_fields = ["name", "created_at", "updated_at", "status", "due_on"]
    permission_classes = [*TenantScopedViewMixin.permission_classes, CanDeleteProject]
    allow_api_keys = True
    idempotent_actions = frozenset({"create", "restore", "bulk", "import_csv", "duplicate"})

    def get_queryset(self):
        trashed = self.action in TRASH_ACTIONS
        queryset = Project.objects.select_related("owner").filter(deleted_at__isnull=not trashed)
        if trashed:
            return queryset.select_related("deleted_by").order_by("-deleted_at", "-id")
        if self.action not in FILTERED_ACTIONS:
            return queryset
        status = self.request.query_params.get("status")
        if status in Project.Status.values:
            queryset = queryset.filter(status=status)
        owner = self.request.query_params.get("owner")
        if owner:
            from accounts.emails import by_username

            # One person, found as sign-in finds a name: older accounts whose
            # names differ only in case are never mixed together. Among every
            # owner and member here, not just the other filters' matches, or an
            # exact name could fall through to its look-alike.
            members = Membership.objects.filter(tenant=self.request.tenant).values("user_id")
            owners = get_user_model().objects.filter(
                Q(pk__in=members) | Q(pk__in=Project.objects.values("owner_id"))
            )
            found = by_username(owners, owner.strip())
            queryset = queryset.filter(owner=found) if found else queryset.none()
        due = self.request.query_params.get("due")
        if due in DUE_FILTERS:
            today = timezone.localdate()
            queryset = queryset.filter(status=Project.Status.ACTIVE, due_on__isnull=False)
            if due == "overdue":
                queryset = queryset.filter(due_on__lt=today)
            else:  # Today and the six days after.
                queryset = queryset.filter(due_on__gte=today, due_on__lt=today + timedelta(days=7))
        return queryset

    def get_object(self):
        project = super().get_object()
        if self.action in LOCKED_ACTIONS:
            # Lock, then read again: the version checked is the one the write replaces.
            # Another request may have trashed, restored or purged it meanwhile (404),
            # or handed it to someone else (permissions are checked again).
            locked = self.get_queryset().select_for_update(of=("self",)).filter(pk=project.pk)
            project = locked.first()
            if project is None:
                raise NotFound()
            self.check_object_permissions(self.request, project)
        if self.action in WRITE_ACTIONS:
            preconditions.check_if_match(
                self.request, project, lambda: ProjectSerializer(project).data
            )
        return project

    def retrieve(self, request, *args, **kwargs):
        project = self.get_object()
        if preconditions.not_modified(request, project):
            return Response(
                status=status.HTTP_304_NOT_MODIFIED,
                headers={"ETag": preconditions.etag(project)},
            )
        return Response(self.get_serializer(project).data)

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        if "name" in request.data:
            lock_tenant(request.tenant)  # A rename checks names too.
        return super().update(request, *args, **kwargs)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        data = getattr(response, "data", None)
        if (
            self.action in ETAG_ACTIONS
            and 200 <= response.status_code < 300
            and isinstance(data, dict)
            and "version" in data
        ):
            response["ETag"] = f'"{data["version"]}"'
        return response

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        # Lock before the serializer checks the name, so two requests can't both
        # pass it with the same name. (enforce() locks only when there is a limit.)
        lock_tenant(request.tenant)
        plans.enforce(request.tenant, "projects")
        return super().create(request, *args, **kwargs)

    def perform_update(self, serializer):
        before = history.snapshot(serializer.instance)
        project = serializer.save()
        history.log_changes(project, before, actor=self.request.user)

    @extend_schema(responses={200: AuditEventSerializer(many=True)})
    @action(
        detail=True,
        methods=["get"],
        pagination_class=NewestFirstCursorPagination,
        serializer_class=AuditEventSerializer,
        # The cursor takes its order from the view's ordering filter, which knows
        # only project fields: ?ordering=name would order events by "name".
        filter_backends=[],
    )
    def history(self, request, pk=None):
        """What happened to this project, newest first: made, changed, handed on,
        trashed, restored. Any member. As long as the activity log keeps events."""
        project = self.get_object()
        events = AuditEvent.objects.filter(target_type="project", target_id=str(project.pk))
        page = self.paginate_queryset(events.order_by("-id"))
        return self.get_paginated_response(AuditEventSerializer(page, many=True).data)

    def perform_create(self, serializer):
        # The tenant comes from the active context, never from the request body.
        project = serializer.save(owner=self.request.user)
        record(project.tenant, Action.PROJECT_CREATED, actor=self.request.user, target=project)

    @extend_schema(
        description=f"Move the project to the trash. It can be restored for "
        f"{settings.PROJECT_TRASH_DAYS} days, then it is deleted for good.",
        parameters=[IF_MATCH],
        responses={204: None, 412: STALE},
    )
    @transaction.atomic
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
    @action(
        detail=False,
        methods=["get"],
        serializer_class=TrashedProjectSerializer,
        # By cursor: a page number would repeat or skip projects as others trash some.
        pagination_class=RecentlyDeletedCursorPagination,
        # Search, but no ?ordering=: the cursor follows deleted_at alone.
        filter_backends=[filters.SearchFilter],
    )
    def trash(self, request):
        """Projects in the trash, most recently deleted first."""
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        return self.get_paginated_response(TrashedProjectSerializer(page, many=True).data)

    @extend_schema(
        request=OwnerSerializer,
        parameters=[IF_MATCH],
        responses={
            200: ProjectSerializer,
            400: OpenApiResponse(description="Not an active member of the tenant."),
            403: OpenApiResponse(description="Not the project's owner nor a tenant admin."),
            412: STALE,
        },
    )
    @action(detail=True, methods=["post"], url_path="owner")
    @transaction.atomic
    def change_owner(self, request, pk=None):
        """Hand the project to another member. Its owner or a tenant admin. The new
        owner is told in their Notifications, and gets its due reminders from now."""
        project = self.get_object()
        if not (project.owner_id == request.user.pk or request.membership.can_manage):
            raise PermissionDenied("Only the project's owner or a tenant admin can hand it on.")
        body = OwnerSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        user = ownership.new_owner(request.tenant, body.validated_data["user"])
        ownership.hand_on(project, user, tenant=request.tenant, actor=request.user)
        return Response(ProjectSerializer(project).data)

    @extend_schema(
        request=RestoreSerializer,
        parameters=[IDEMPOTENCY_KEY],
        responses={
            201: ProjectSerializer,
            409: OpenApiResponse(description="The name asked for is taken (code name_taken)."),
        },
    )
    @action(detail=True, methods=["post"])
    @transaction.atomic
    def duplicate(self, request, pk=None):
        """Make a new, active project from this one: its description and due date,
        owned by you. Named ``name`` if given, else "<name> (copy)", "(copy 2)"...
        Any member; the plan's project limit applies."""
        source = self.get_object()
        lock_tenant(request.tenant)  # So the name chosen below can't race a create.
        plans.enforce(request.tenant, "projects")
        body = RestoreSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        name = body.validated_data.get("name")
        if name and _taken(name):
            return Response(
                {
                    "detail": f"There is already a project called “{name}”.",
                    "code": "name_taken",
                    "name": name,
                },
                status=status.HTTP_409_CONFLICT,
            )
        project = Project.objects.create(
            name=name or _copy_name(source.name),
            description=source.description,
            due_on=source.due_on,
            owner=request.user,
        )
        record(
            request.tenant,
            Action.PROJECT_CREATED,
            actor=request.user,
            target=project,
            data={"copied_from": source.name, "copied_from_id": source.pk},
        )
        return Response(ProjectSerializer(project).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        request=RestoreSerializer,
        parameters=[IDEMPOTENCY_KEY],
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
        # Lock first, so the name check below can't race a create (and in the
        # same order as a rename: tenant, then project).
        lock_tenant(request.tenant)
        project = self.get_object()
        plans.enforce(request.tenant, "projects")
        body = RestoreSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        name = body.validated_data.get("name") or project.name
        if live_named(Project.objects, name).exists():
            return Response(
                {
                    "detail": f"There is already a project called “{name}”. "
                    "Restore this one under another name.",
                    "code": "name_taken",
                    "name": name,
                },
                status=status.HTTP_409_CONFLICT,
            )
        old_name = project.name
        project.name = name
        project.deleted_at = None
        project.deleted_by = None
        project.save(update_fields=["name", "deleted_at", "deleted_by", "updated_at"])
        record(
            request.tenant,
            Action.PROJECT_RESTORED,
            actor=request.user,
            target=project,
            data={"renamed_from": old_name} if old_name != name else None,
        )
        return Response(ProjectSerializer(project).data)

    @extend_schema(
        request=BulkSerializer,
        parameters=[IDEMPOTENCY_KEY],
        responses={
            200: BulkResultSerializer,
            403: OpenApiResponse(description="Not allowed to trash or restore some (ids)."),
            404: OpenApiResponse(description="Some ids aren't there (ids)."),
            409: OpenApiResponse(description="Restoring would repeat a live name (ids)."),
        },
    )
    @action(detail=False, methods=["post"])
    @transaction.atomic
    def bulk(self, request):
        """Set the status of, trash, restore or hand on up to 100 projects in one go.

        All or nothing: if any project can't be changed, none is, and the answer
        lists the ids that stood in the way. Trash, restore and set_owner need
        the same rights as for one project (its owner, or a tenant admin). Each project
        changed is audited as if done one by one."""
        body = BulkSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        ids, act = body.validated_data["ids"], body.validated_data["action"]
        if act == "restore":
            # Lock first, so the name check below can't race a create.
            lock_tenant(request.tenant)
        projects = list(
            Project.objects.select_related("owner")
            .filter(pk__in=ids, deleted_at__isnull=act != "restore")
            .select_for_update(of=("self",))
            .order_by("pk")
        )
        missing = sorted(set(ids) - {p.pk for p in projects})
        if missing:
            where = "in the trash" if act == "restore" else "here"
            return self._bulk_refusal(
                status.HTTP_404_NOT_FOUND, "not_found", f"Some projects aren't {where}.", missing
            )
        if act in ("trash", "restore", "set_owner") and not request.membership.can_manage:
            denied = [p.pk for p in projects if p.owner_id != request.user.pk]
            if denied:
                return self._bulk_refusal(
                    status.HTTP_403_FORBIDDEN,
                    "permission_denied",
                    CanDeleteProject.message,
                    denied,
                )
        if act == "restore":
            clashing = self._restore_clashes(projects)
            if clashing:
                return self._bulk_refusal(
                    status.HTTP_409_CONFLICT,
                    "name_taken",
                    "Some of these would have the same name as a live project, or as each "
                    "other. Restore those one by one under another name.",
                    clashing,
                )
            # Last, so a wrong id or a missing right is reported as such.
            plans.enforce(request.tenant, "projects", adding=len(projects))
        if act == "set_owner":
            user = ownership.new_owner(request.tenant, body.validated_data["user"])
        now = timezone.now()
        for project in projects:
            if act == "set_owner":
                ownership.hand_on(
                    project, user, tenant=request.tenant, actor=request.user, bulk=True
                )
            elif act == "set_status":
                before = history.snapshot(project)
                project.status = body.validated_data["status"]
                project.save(update_fields=["status", "updated_at"])
                history.log_changes(project, before, actor=request.user, bulk=True)
            elif act == "trash":
                project.deleted_at, project.deleted_by = now, request.user
                project.save(update_fields=["deleted_at", "deleted_by", "updated_at"])
                record(
                    request.tenant,
                    Action.PROJECT_TRASHED,
                    actor=request.user,
                    target=project,
                    data={"name": project.name, "status": project.status, "bulk": True},
                )
            else:
                project.deleted_at, project.deleted_by = None, None
                project.save(update_fields=["deleted_at", "deleted_by", "updated_at"])
                record(
                    request.tenant,
                    Action.PROJECT_RESTORED,
                    actor=request.user,
                    target=project,
                    data={"bulk": True},
                )
        return Response({"results": ProjectSerializer(projects, many=True).data})

    @extend_schema(
        request=ImportSerializer,
        parameters=[IDEMPOTENCY_KEY],
        responses={
            200: ImportResultSerializer,
            201: ImportResultSerializer,
            400: OpenApiResponse(
                description="The file can't be read (detail), or some rows are wrong "
                "(code invalid_rows, with every row and its errors)."
            ),
        },
    )
    @action(detail=False, methods=["post"], url_path="import")
    @transaction.atomic
    def import_csv(self, request):
        """Make projects from CSV text: all of them, or none if any row is wrong.

        Send ``dry_run: true`` first to see every row and its errors without
        making anything. The plan's project limit counts the whole file."""
        body = ImportSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        dry_run = body.validated_data["dry_run"]
        try:
            rows = importer.parse(body.validated_data["csv"])
        except importer.FileError as exc:
            return Response(
                {"detail": str(exc), "code": "unreadable_file"}, status=status.HTTP_400_BAD_REQUEST
            )
        if not dry_run:
            lock_tenant(request.tenant)  # So the name check below can't race a create.
        # On a dry run too, so the preview says if the plan has no room.
        plans.enforce(request.tenant, "projects", adding=len(rows))
        owners = _owners(request.tenant, rows)
        ok = importer.check(rows, owners)
        result = {"dry_run": dry_run, "created": 0, "rows": [r.as_dict() for r in rows]}
        if not ok:
            return Response(
                {
                    "detail": "Some lines need fixing. Nothing was imported.",
                    "code": "invalid_rows",
                    **result,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        if dry_run:
            return Response(result)
        for row in rows:
            project = Project.objects.create(
                name=row.name,
                description=row.description,
                status=row.status,
                due_on=row.due_date,
                owner=request.user,
            )
            record(
                request.tenant,
                Action.PROJECT_CREATED,
                actor=request.user,
                target=project,
                data={"import": True},
            )
            if row.owner:  # Logged and told like any hand-on; a no-op if it's the importer.
                owner = owners[row.owner]
                ownership.hand_on(project, owner, tenant=request.tenant, actor=request.user)
        result["created"] = len(rows)
        return Response(result, status=status.HTTP_201_CREATED)

    @extend_schema(
        parameters=[
            OpenApiParameter("status", str, description="Only projects with this status."),
            OpenApiParameter("owner", str, description="Only projects this user owns."),
            OpenApiParameter("due", str, enum=sorted(DUE_FILTERS)),
            OpenApiParameter("search", str),
            OpenApiParameter("ordering", str),
        ],
        responses={
            (200, "text/csv"): OpenApiResponse(
                OpenApiTypes.STR,
                description="The live projects that match, in the importer's columns "
                "(name, description, status, due_on, owner).",
            )
        },
    )
    @action(
        detail=False,
        methods=["get"],
        url_path="export",
        # Each download reads every live project and is logged: limited like the
        # other exports, though more loosely (people download it as they work).
        throttle_classes=[*API_KEY_THROTTLES, _ProjectExportThrottle],
    )
    def export_csv(self, request):
        """Download the projects the list would show (same filters, every page) as
        CSV. The file can be imported again as it is, up to the import's row limit.
        An owner who is no longer an active member is left blank."""
        member = Membership.objects.filter(
            tenant=request.tenant, user=OuterRef("owner"), user__is_active=True
        )
        projects = self.filter_queryset(self.get_queryset()).annotate(
            owner_is_member=Exists(member)
        )
        # Logged like the activity log's own download: who took a copy, with which filters.
        record(
            request.tenant,
            Action.PROJECTS_EXPORTED,
            actor=request.user,
            data={k: v for k, v in request.query_params.items() if k in EXPORT_FILTERS},
        )
        stamp = timezone.now().strftime("%Y-%m-%d")
        name = f"{request.tenant.slug}-projects-{stamp}.csv"
        return csv_export.response(projects, request.tenant, name)

    @staticmethod
    def _bulk_refusal(code: int, name: str, detail: str, ids: list[int]) -> Response:
        return Response({"detail": detail, "code": name, "ids": ids}, status=code)

    @staticmethod
    def _restore_clashes(projects) -> list[int]:
        """Ids whose name (in any case) a live project has, or another of these has."""
        folded = fold(p.name for p in projects)
        names = Counter(folded[p.name] for p in projects)
        live = set(
            Project.objects.annotate(lower_name=Lower("name"))
            .filter(deleted_at__isnull=True, lower_name__in=list(names))
            .values_list("lower_name", flat=True)
        )
        return [p.pk for p in projects if folded[p.name] in live or names[folded[p.name]] > 1]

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


@extend_schema_view(
    list=extend_schema(tags=["projects"]),
    create=extend_schema(tags=["projects"]),
    partial_update=extend_schema(tags=["projects"]),
    destroy=extend_schema(tags=["projects"]),
)
class CommentViewSet(
    TenantScopedViewMixin,
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """Comments on a project, oldest first. Any member reads and writes them.

    Only the author edits a comment. The author, or a tenant owner or admin,
    deletes one; a deletion by someone else goes in the activity log. A project
    in the trash has no comments to show (they come back with it).
    """

    serializer_class = CommentSerializer
    pagination_class = OldestFirstCursorPagination
    lookup_value_converter = "int"
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]
    allow_api_keys = True

    def project(self) -> Project:
        if not hasattr(self, "_project"):
            project = Project.objects.filter(
                pk=self.kwargs["project_pk"], deleted_at__isnull=True
            ).first()
            if project is None:
                raise NotFound("No such project.")
            self._project = project
        return self._project

    def get_queryset(self):
        return Comment.objects.filter(project=self.project())

    def _live_project(self) -> Project:
        """The project, locked and read afresh (as trashing locks it): trashed or
        purged meanwhile, it's a 404, not a comment written in the trash (whose
        mentions would notify) or a failed insert."""
        project = (
            Project.objects.select_for_update(no_key=True)
            .filter(pk=self.project().pk, deleted_at__isnull=True)
            .first()
        )
        if project is None:
            raise NotFound("No such project.")
        return project

    @transaction.atomic  # The comment and the notifications of whom it mentions, or neither.
    def perform_create(self, serializer):
        user = self.request.user
        comment = serializer.save(
            project=self._live_project(), author=user, author_username=user.get_username()
        )
        self._tell(comment, mentions.mentioned_members(self.request.tenant, comment.body, user))

    @transaction.atomic
    def perform_update(self, serializer):
        if serializer.instance.author_id != self.request.user.pk:
            raise PermissionDenied("Only its author can edit a comment.")
        tenant, user = self.request.tenant, self.request.user
        self._live_project()  # Before the comment: the order trashing takes them.
        # Locked, and read afresh: two saves at once (a double click) must not both
        # start from the old body, and so both tell the same people.
        locked = Comment.objects.select_for_update().filter(pk=serializer.instance.pk).first()
        if locked is None:
            raise NotFound("This comment was deleted.")  # Meanwhile.
        serializer.instance = locked
        # Everyone named, not only the first MAX_MENTIONS: someone still named keeps
        # their line even when the edit names more people.
        before = mentions.mentioned_user_ids(tenant, serializer.instance.body) - {user.pk}
        comment = serializer.save(edited_at=timezone.now())
        now = mentions.mentioned_user_ids(tenant, comment.body) - {user.pk}
        # Only people the edit newly mentions: fixing a typo doesn't mail everyone again.
        # People it no longer names lose the line in their inbox.
        from notifications.models import Notification

        Notification.objects.filter(comment=comment, kind="mention").exclude(
            user_id__in=now
        ).delete()
        # Capped for the comment as a whole, however often it is edited: everyone it
        # has ever told counts (``mentions_sent``), not only the lines left now, or
        # edits naming new people each time would mail without end. Picked among
        # those the edit adds.
        room = mentions.MAX_MENTIONS - comment.mentions_sent
        added = list(
            get_user_model()
            .objects.filter(pk__in=now - before, is_active=True)
            .order_by("pk")[: max(room, 0)]
        )
        self._tell(comment, added)

    def _tell(self, comment, users) -> None:
        if not users:
            return
        from accounts.emails import queue
        from notifications.services import notify

        from .tasks import send_mention_emails

        notify(
            users, "mention", tenant=self.request.tenant, actor=self.request.user, comment=comment
        )
        Comment.objects.filter(pk=comment.pk).update(mentions_sent=F("mentions_sent") + len(users))
        comment.mentions_sent += len(users)
        queue(send_mention_emails, comment.pk, [u.pk for u in users])

    def perform_destroy(self, instance):
        mine = instance.author_id == self.request.user.pk
        if not mine and not self.request.membership.can_manage:
            raise PermissionDenied("Only its author or a tenant admin can delete a comment.")
        with transaction.atomic():
            # Locked and read afresh: deleted twice at once, the second is a 404
            # and isn't logged again.
            instance = Comment.objects.select_for_update().filter(pk=instance.pk).first()
            if instance is None:
                raise NotFound("This comment was deleted.")
            if not mine:
                record(
                    self.request.tenant,
                    Action.COMMENT_DELETED,
                    actor=self.request.user,
                    target=self.project(),
                    data={"author": instance.author_username, "comment": instance.pk},
                )
            instance.delete()


def _owners(tenant, rows) -> dict:
    """The tenant's active members named in ``rows``' owner column, by the name as
    written there. Found as a single hand-on finds them (``ownership.new_owner``):
    in any case, never a guess between older look-alike names."""
    from accounts.emails import by_username

    wanted = {row.owner for row in rows if row.owner}
    if not wanted:
        return {}
    members = Membership.objects.filter(tenant=tenant).values("user_id")
    users = get_user_model().objects.filter(is_active=True, pk__in=members)
    found = {name: by_username(users, name) for name in wanted}
    return {name: user for name, user in found.items() if user is not None}


def _taken(name: str) -> bool:
    return live_named(Project.objects, name).exists()


def _copy_name(name: str) -> str:
    """The first free "<name> (copy)", "<name> (copy 2)"..., cut to fit the column."""
    limit = Project._meta.get_field("name").max_length
    for n in range(1, 1000):
        suffix = " (copy)" if n == 1 else f" (copy {n})"
        candidate = name[: limit - len(suffix)].rstrip() + suffix
        if not _taken(candidate):
            return candidate
    raise ValidationError({"name": "Choose a name for the copy."})
