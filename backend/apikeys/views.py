from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.response import Response

from audit.log import Action, record
from tenancy.mixins import TenantScopedViewMixin
from tenancy.models import Membership

from . import keys
from .models import ApiKey
from .serializers import (
    ApiKeySerializer,
    CreateApiKeySerializer,
    CreatedApiKeySerializer,
    RenameApiKeySerializer,
)


class ApiKeyViewSet(
    TenantScopedViewMixin,
    mixins.ListModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """Your API keys in this tenant. Owners and admins also see (and can revoke)
    everyone's, so a departing member's keys can be cleaned up."""

    serializer_class = ApiKeySerializer
    lookup_value_converter = "int"
    pagination_class = None
    allow_api_keys = False  # Keys can't make or revoke keys.

    def get_queryset(self):
        queryset = ApiKey.objects.select_related("user")
        if not self.request.membership.can_manage:
            queryset = queryset.filter(user=self.request.user)
        return queryset

    @extend_schema(
        request=CreateApiKeySerializer,
        responses={
            201: CreatedApiKeySerializer,
            400: OpenApiResponse(description="Invalid input, or too many keys."),
        },
    )
    @transaction.atomic
    def create(self, request):
        serializer = CreateApiKeySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        # Lock the membership first: concurrent creates would each count the
        # keys before any was added, and all pass the limit.
        if not Membership.objects.select_for_update().filter(pk=request.membership.pk).exists():
            raise PermissionDenied("You are no longer a member of this tenant.")  # Meanwhile.
        mine = ApiKey.objects.filter(user=request.user)
        if mine.count() >= settings.API_KEYS_PER_USER:
            limit = settings.API_KEYS_PER_USER
            raise ValidationError({"detail": f"You can have {limit} keys here. Revoke one first."})
        key, prefix, key_hash = keys.generate()
        days = data.get("expires_in_days")
        api_key = ApiKey.objects.create(
            user=request.user,
            membership=request.membership,
            name=data["name"],
            prefix=prefix,
            key_hash=key_hash,
            read_only=data["read_only"],
            expires_at=timezone.now() + timedelta(days=days) if days else None,
        )
        record(
            request.tenant,
            Action.API_KEY_CREATED,
            actor=request.user,
            target=api_key,
            data={"name": api_key.name, "read_only": api_key.read_only},
        )
        from accounts.notices import notify

        notify(request.user, "api_key_created")
        api_key.key = key  # Only in this response; never stored.
        body = CreatedApiKeySerializer(api_key, context={"request": request}).data
        return Response(body, status=status.HTTP_201_CREATED)

    @extend_schema(
        request=RenameApiKeySerializer,
        responses={
            200: ApiKeySerializer,
            403: OpenApiResponse(description="Not your key."),
        },
    )
    @transaction.atomic
    def partial_update(self, request, pk=None):
        """Rename one of your keys (only its name changes; the key itself doesn't)."""
        # Locked and read afresh: revoked meanwhile is a 404, not a failed save.
        api_key = ApiKey.objects.select_for_update().filter(pk=self.get_object().pk).first()
        if api_key is None:
            raise NotFound("This key was revoked.")
        if api_key.user_id != request.user.pk:
            raise PermissionDenied("You can only rename your own keys.")
        serializer = RenameApiKeySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        name = serializer.validated_data["name"]  # Trimmed; blank is refused.
        if name != api_key.name:
            record(
                request.tenant,
                Action.API_KEY_RENAMED,
                actor=request.user,
                target=api_key,
                data={"from": api_key.name, "to": name},
            )
            api_key.name = name
            api_key.save(update_fields=["name"])
        return Response(ApiKeySerializer(api_key, context={"request": request}).data)

    @transaction.atomic
    def perform_destroy(self, instance):
        # Who may revoke, as of now: an admin demoted meanwhile may not revoke
        # others' keys. The membership before the key, as creating one locks them.
        membership = (
            Membership.objects.select_for_update().filter(pk=self.request.membership.pk).first()
        )
        if membership is None:
            raise PermissionDenied("You are no longer a member of this tenant.")
        # Locked and read afresh: revoked twice at once, the second is a 404 and
        # isn't logged again.
        instance = (
            ApiKey.objects.select_for_update(of=("self",))
            .filter(pk=instance.pk)
            .select_related("user")
            .first()
        )
        if instance is None:
            raise NotFound("This key was revoked.")
        if instance.user_id != self.request.user.pk and not membership.can_manage:
            raise PermissionDenied("You can only revoke your own keys.")
        record(
            self.request.tenant,
            Action.API_KEY_REVOKED,
            actor=self.request.user,
            data={"name": instance.name, "owner": instance.user.get_username()},
        )
        instance.delete()
