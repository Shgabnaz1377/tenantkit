import csv

from django.db import IntegrityError, transaction
from django.db.models import Count, Exists, OuterRef, Subquery
from django.db.models.functions import Coalesce
from django.http import HttpResponse
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiResponse, extend_schema, extend_schema_view
from rest_framework import generics, mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from accounts import two_factor
from accounts.models import TwoFactor
from accounts.throttles import JoinIPThrottle, confirm_password
from apikeys.throttles import API_KEY_THROTTLES
from audit.csv_export import safe
from audit.log import Action, record

from . import invite_links, members, plans
from .export import attachment, export_tenant
from .lifecycle import close_tenant, still_owner
from .mixins import TenantScopedViewMixin
from .models import Invitation, InviteLink, Membership, Tenant, TenantTheme
from .permissions import IsTenantAdmin, IsTenantMember, ReadOnlyOrTenantAdmin
from .serializers import (
    CloseTenantSerializer,
    CreatedInviteLinkSerializer,
    CurrentTenantSerializer,
    InvitationCreateSerializer,
    InvitationSerializer,
    InviteLinkCreateSerializer,
    InviteLinkSerializer,
    JoinPreviewSerializer,
    MemberRoleSerializer,
    MemberSerializer,
    MembershipTenantSerializer,
    MyInvitationSerializer,
    PlanSerializer,
    TenantCreateSerializer,
    TenantSecuritySerializer,
    TenantSecurityUpdateSerializer,
    TenantThemeSerializer,
)
from .services import create_tenant


def _projects_owned():
    """How many live projects in the membership's tenant its user owns."""
    from projects.models import Project

    owned = (
        Project.all_tenants.filter(
            tenant=OuterRef("tenant"), owner=OuterRef("user"), deleted_at__isnull=True
        )
        .order_by()
        .values("owner")
        .annotate(n=Count("pk"))
        .values("n")
    )
    return Coalesce(Subquery(owned), 0)


def _has_two_factor():
    return Exists(TwoFactor.objects.filter(user=OuterRef("user"), confirmed_at__isnull=False))


class TenantListCreateView(generics.ListCreateAPIView):
    """GET: tenants the user belongs to. POST: create a tenant and become its owner."""

    permission_classes = [IsAuthenticated]
    pagination_class = None
    # A user with no tenant yet must be able to create their first one.
    allow_without_tenant = True

    def get_serializer_class(self):
        if self.request.method == "POST":
            return TenantCreateSerializer
        return MembershipTenantSerializer

    def get_queryset(self):
        return (
            Membership.objects.filter(user=self.request.user, tenant__is_active=True)
            .select_related("tenant")
            .order_by("tenant__name")
        )

    @extend_schema(request=TenantCreateSerializer, responses={201: MembershipTenantSerializer})
    def create(self, request, *args, **kwargs):
        serializer = TenantCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                membership = create_tenant(request.user, **serializer.validated_data)
        except IntegrityError as exc:
            # Lost a race with another request for the same slug.
            raise ValidationError({"slug": ["That address was just taken. Try another."]}) from exc
        data = MembershipTenantSerializer(membership).data
        return Response(data, status=status.HTTP_201_CREATED)


class TenantThemeView(generics.RetrieveUpdateAPIView):
    """Theme of the tenant this request resolves to.

    Reading is public (the login page is branded before sign-in); writing needs
    an owner/admin membership in that tenant.
    """

    serializer_class = TenantThemeSerializer
    permission_classes = [ReadOnlyOrTenantAdmin]
    # Reading is public, so a signed-in user who has no tenant yet may read it too.
    allow_without_tenant = True

    def get_object(self):
        tenant = getattr(self.request, "tenant", None)
        if tenant is None:
            raise NotFound("No tenant in this request. Use a tenant subdomain or X-Tenant.")
        theme, _ = TenantTheme.objects.select_related("tenant").get_or_create(tenant=tenant)
        return theme

    @transaction.atomic
    def perform_update(self, serializer):
        before = {field: getattr(serializer.instance, field) for field in serializer.validated_data}
        theme = serializer.save()
        changed = {
            field: {"from": before[field], "to": getattr(theme, field)}
            for field in before
            if before[field] != getattr(theme, field)
        }
        if changed:
            record(theme.tenant, Action.THEME_UPDATED, actor=self.request.user, data=changed)


class _ExportOnlyThrottle(ScopedRateThrottle):
    """The scoped rate, for the ``export_csv`` action alone."""

    def allow_request(self, request, view):
        if view.action != "export_csv":
            return True
        return super().allow_request(request, view)


MEMBER_COLUMNS = [
    "username",
    "email",
    "role",
    "joined_on",
    "active",
    "two_factor",
    "projects_owned",
]


@extend_schema_view(
    partial_update=extend_schema(request=MemberRoleSerializer, responses=MemberSerializer),
)
class MemberViewSet(
    TenantScopedViewMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    """Members of the current tenant.

    Every member can list them. Owners and admins re-role and remove members;
    anyone can remove themselves (leave). New members arrive through
    invitations. The rules are in ``tenancy.members``.
    """

    serializer_class = MemberSerializer
    pagination_class = None
    lookup_value_converter = "int"
    # The download shares the "export" rate (default 10 an hour) with the other
    # personal-data downloads: tenant data, account data, the activity log.
    throttle_classes = [*API_KEY_THROTTLES, _ExportOnlyThrottle]
    throttle_scope = "export"

    def get_queryset(self):
        # Membership is not a TenantScopedModel (it *defines* tenancy), so the
        # tenant filter is explicit here.
        return (
            Membership.objects.filter(tenant=self.request.tenant)
            .select_related("user", "tenant")
            .annotate(has_two_factor=_has_two_factor(), owned=_projects_owned())
            .order_by("created_at", "id")
        )

    def partial_update(self, request, *args, **kwargs):
        payload = MemberRoleSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        membership = members.change_role(
            request.membership, self.get_object(), payload.validated_data["role"]
        )
        return Response(self.get_serializer(membership).data)

    def destroy(self, request, *args, **kwargs):
        members.remove_member(request.membership, self.get_object())
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        responses={
            (200, "text/csv"): OpenApiResponse(
                OpenApiTypes.STR,
                description="Every member: username, email, role, joined_on, active, "
                "two_factor, projects_owned.",
            )
        },
    )
    @action(detail=False, methods=["get"], url_path="export")
    def export_csv(self, request):
        """Download the member list as CSV. Owners and admins only, since it has
        everyone's email address; each download is logged."""
        if not request.membership.can_manage:
            raise PermissionDenied("Only owners and admins can download the member list.")
        record(request.tenant, Action.MEMBERS_EXPORTED, actor=request.user)
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        stamp = timezone.now().strftime("%Y-%m-%d")
        name = f"{request.tenant.slug}-members-{stamp}.csv"
        response["Content-Disposition"] = f'attachment; filename="{name}"'
        response["Cache-Control"] = "no-store"
        response.write("\ufeff")  # Byte-order mark: Excel then reads the file as UTF-8.
        writer = csv.writer(response)
        writer.writerow(MEMBER_COLUMNS)
        for m in self.get_queryset():
            writer.writerow(
                [
                    safe(m.user.get_username()),
                    safe(m.user.email),
                    m.role,
                    timezone.localdate(m.created_at).isoformat(),
                    "yes" if m.user.is_active else "no",
                    "yes" if m.has_two_factor else "no",
                    m.owned,
                ]
            )
        return response


@extend_schema_view(
    create=extend_schema(request=InvitationCreateSerializer, responses={201: InvitationSerializer})
)
class InvitationViewSet(
    TenantScopedViewMixin,
    mixins.ListModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """Pending invitations to the current tenant. Owners and admins only."""

    serializer_class = InvitationSerializer
    permission_classes = [*TenantScopedViewMixin.permission_classes, IsTenantAdmin]
    pagination_class = None
    lookup_value_converter = "int"

    def get_queryset(self):
        return Invitation.objects.filter(expires_at__gt=timezone.now()).select_related("invited_by")

    def create(self, request, *args, **kwargs):
        payload = InvitationCreateSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        invitation = members.invite(
            request.membership,
            payload.validated_data["user"],
            payload.validated_data["role"],
            resend=payload.validated_data["resend"],
        )
        return Response(self.get_serializer(invitation).data, status=status.HTTP_201_CREATED)

    def perform_destroy(self, instance):
        members.revoke(self.request.membership, instance)


class MyInvitationViewSet(viewsets.GenericViewSet):
    """Invitations addressed to the signed-in user, from any tenant.

    Not a TenantScopedViewMixin view on purpose: these invitations belong to
    tenants the user is not in yet, so no tenant may be active (row-level
    security would hide them).
    """

    serializer_class = MyInvitationSerializer
    permission_classes = [IsAuthenticated]
    # Someone who belongs to no tenant yet must be able to accept an invitation.
    allow_without_tenant = True
    pagination_class = None
    lookup_value_converter = "int"

    def get_queryset(self):
        return members.invitations_for(self.request.user)

    def list(self, request):
        return Response(self.get_serializer(self.get_queryset(), many=True).data)

    @extend_schema(request=None, responses={200: MembershipTenantSerializer})
    @action(detail=True, methods=["post"])
    def accept(self, request, pk=None):
        membership = members.accept(request.user, int(pk))
        return Response(MembershipTenantSerializer(membership).data)

    @extend_schema(request=None, responses={204: None})
    @action(detail=True, methods=["post"])
    def decline(self, request, pk=None):
        members.decline(request.user, int(pk))
        return Response(status=status.HTTP_204_NO_CONTENT)


class CurrentTenantView(generics.GenericAPIView):
    """Which tenant this host or X-Tenant names, if any. Public; never 404 for "none".

    The SPA calls it on start-up, before anyone signs in, to decide whether the
    page is pinned to a tenant subdomain and should be branded. Plain
    ``example.com`` answers ``{"tenant": null}``. An unknown subdomain is still
    a 404 from the middleware.
    """

    authentication_classes = []
    permission_classes = [AllowAny]
    serializer_class = CurrentTenantSerializer

    def get(self, request):
        tenant = getattr(request, "tenant", None)
        data = {"tenant": tenant.slug if tenant else None, "name": tenant.name if tenant else None}
        return Response(self.get_serializer(data).data)


class CloseTenantView(generics.GenericAPIView):
    """Close the current tenant (owners only). Its data is purged after a grace period."""

    permission_classes = [IsTenantMember]
    serializer_class = CloseTenantSerializer

    @extend_schema(
        tags=["tenancy"],
        responses={
            204: None,
            400: OpenApiResponse(description="Wrong password, or the slug doesn't match."),
            403: OpenApiResponse(description="Only owners can close a tenant."),
        },
    )
    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if serializer.validated_data["slug"] != request.tenant.slug:
            raise ValidationError({"slug": ["Type the tenant's slug exactly to confirm."]})
        if request.membership.role != Membership.Role.OWNER:
            raise PermissionDenied("Only owners can close a tenant.")
        confirm_password(request.user, serializer.validated_data["password"])
        # As for deleting the account: a stolen session plus the password is not enough.
        with transaction.atomic():
            two_factor.require_code_if_enabled(request.user, serializer.validated_data.get("code"))
            close_tenant(request.membership)
        _revoke_own(request.user, serializer.validated_data.get("refresh"))
        return Response(status=status.HTTP_204_NO_CONTENT)


def _revoke_own(user, token: str | None) -> None:
    """Blacklist ``token`` if it is a valid refresh token of ``user``; else nothing."""
    if not token:
        return
    from rest_framework_simplejwt.exceptions import TokenError
    from rest_framework_simplejwt.settings import api_settings
    from rest_framework_simplejwt.tokens import RefreshToken

    try:
        refresh = RefreshToken(token)
    except TokenError:
        return
    if str(refresh.get(api_settings.USER_ID_CLAIM)) == str(user.pk):
        refresh.blacklist()


class ExportTenantView(generics.GenericAPIView):
    """Download everything the tenant holds as one JSON document (owners only)."""

    permission_classes = [IsTenantMember]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "export"

    @extend_schema(
        tags=["tenancy"],
        responses={
            200: OpenApiResponse(
                description="A `tenantkit.tenant-export` JSON document: tenant, theme, "
                "members, invitations, projects and the audit log."
            ),
            403: OpenApiResponse(description="Only owners can export a tenant."),
        },
    )
    def get(self, request):
        if request.membership.role != Membership.Role.OWNER:
            raise PermissionDenied("Only owners can export a tenant.")
        document = export_tenant(request.tenant)
        # Recorded after building, so the export doesn't contain its own event.
        record(request.tenant, Action.TENANT_EXPORTED, actor=request.user)
        return attachment(document, f"{request.tenant.slug}-export")


class TenantSecurityView(generics.GenericAPIView):
    """Whether members must use two-factor sign-in. Owners and admins read; owners change.

    Changing it either way takes the owner's own two-factor code: turning it on
    needs it on for them anyway, and a stolen session must not turn it off.
    Members without it then can't open the tenant (API keys included) until they
    turn it on; their account pages still work.
    """

    permission_classes = [IsTenantAdmin]
    serializer_class = TenantSecuritySerializer

    def _body(self, tenant):
        without = (
            Membership.objects.filter(tenant=tenant)
            .annotate(has_two_factor=_has_two_factor())
            .filter(has_two_factor=False)
            .count()
        )
        return {
            "require_two_factor": tenant.require_two_factor,
            "members_without_two_factor": without,
        }

    @extend_schema(tags=["tenancy"])
    def get(self, request):
        return Response(self.get_serializer(self._body(request.tenant)).data)

    @extend_schema(
        tags=["tenancy"],
        request=TenantSecurityUpdateSerializer,
        responses={
            200: TenantSecuritySerializer,
            400: OpenApiResponse(description="Wrong code, or two-factor is off for you."),
            403: OpenApiResponse(description="Only owners can change this."),
        },
    )
    def patch(self, request):
        payload = TenantSecurityUpdateSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        if request.membership.role != Membership.Role.OWNER:
            raise PermissionDenied("Only owners can change this.")
        if not two_factor.is_enabled(request.user):
            raise ValidationError(
                {"require_two_factor": ["Turn on two-factor sign-in for your own account first."]}
            )
        wanted = payload.validated_data["require_two_factor"]
        with transaction.atomic():
            # Two-factor, then the tenant, then the membership: the order closing
            # the tenant and deleting the account take them, so none can deadlock.
            two_factor.lock_device(request.user)
            tenant = Tenant.objects.select_for_update(no_key=True).get(pk=request.tenant.pk)
            still_owner(request.membership, "Only owners can change this.")
            if tenant.require_two_factor != wanted:
                # Only for a real change, and inside it: a recovery code is used up
                # by checking it, so a request that changes nothing (or fails to
                # save) must not cost one.
                two_factor.check_code(request.user, payload.validated_data["code"])
                tenant.require_two_factor = wanted
                tenant.save(update_fields=["require_two_factor"])
                record(
                    tenant,
                    Action.TWO_FACTOR_REQUIRED if wanted else Action.TWO_FACTOR_OPTIONAL,
                    actor=request.user,
                )
        return Response(self.get_serializer(self._body(tenant)).data)


class PlanView(TenantScopedViewMixin, generics.GenericAPIView):
    """The tenant's plan, its limits and how much of each it uses. Any member.

    Plans are changed by the operator (Django admin or ``manage.py set_plan``).
    """

    serializer_class = PlanSerializer
    allow_api_keys = True  # Read-only, and handy for monitoring usage.

    def get(self, request):
        tenant = request.tenant
        body = {"plan": tenant.plan, "label": plans.label(tenant), "usage": plans.usage(tenant)}
        return Response(self.get_serializer(body).data)


class InviteLinkViewSet(
    TenantScopedViewMixin,
    mixins.ListModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """Invite links to the current tenant. Owners and admins only."""

    serializer_class = InviteLinkSerializer
    permission_classes = [*TenantScopedViewMixin.permission_classes, IsTenantAdmin]
    pagination_class = None
    lookup_value_converter = "int"

    def get_queryset(self):
        # Whether it still works also turns on its maker (see invite_links.find).
        return InviteLink.objects.select_related("created_by").annotate(
            maker_entitled=invite_links.creator_still_entitled()
        )

    @extend_schema(request=InviteLinkCreateSerializer, responses={201: CreatedInviteLinkSerializer})
    @transaction.atomic
    def create(self, request):
        from accounts.emails import app_link

        body = InviteLinkCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        data = body.validated_data
        link, token = invite_links.create(
            request.membership,
            role=data["role"],
            days=data["expires_in_days"],
            max_uses=data.get("max_uses"),
            allowed_domain=data.get("allowed_domain", ""),
        )
        link.url = app_link("/join", token=token)
        return Response(CreatedInviteLinkSerializer(link).data, status=status.HTTP_201_CREATED)

    @transaction.atomic
    def perform_destroy(self, instance):
        invite_links.revoke(self.request.membership, instance)


class JoinView(generics.GenericAPIView):
    """Use an invite link. ``GET`` shows where it leads (no sign-in needed, so the
    page can say what you'd join); ``POST`` joins, signed in, with or without a
    tenant. Unknown, expired and used-up links all answer 404 alike."""

    allow_without_tenant = True
    serializer_class = JoinPreviewSerializer
    throttle_classes = [JoinIPThrottle]

    def get_permissions(self):
        return [AllowAny()] if self.request.method == "GET" else [IsAuthenticated()]

    def get(self, request, token):
        link = invite_links.find(token)
        return Response(
            {
                "tenant": link.tenant.slug,
                "tenant_name": link.tenant.name,
                "role": link.role,
                "allowed_domain": link.allowed_domain,
            }
        )

    @extend_schema(request=None, responses={200: MembershipTenantSerializer})
    def post(self, request, token):
        membership, _ = invite_links.join(request.user, token)
        return Response(MembershipTenantSerializer(membership).data)
