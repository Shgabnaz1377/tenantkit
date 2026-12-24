from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import generics
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from config.pagination import NewestFirstCursorPagination

from .serializers import MarkReadSerializer, NotificationSerializer, UnreadSerializer
from .services import visible_to


class InboxView:
    """Mine alone, from any tenant or none. A session, never an API key."""

    permission_classes = [IsAuthenticated]
    allow_without_tenant = True
    allow_api_keys = False


class NotificationListView(InboxView, generics.ListAPIView):
    """My notifications, newest first. ``?unread=true`` for the unread ones alone."""

    serializer_class = NotificationSerializer
    pagination_class = NewestFirstCursorPagination

    def get_queryset(self):
        rows = visible_to(self.request.user).select_related(
            "tenant", "comment__project", "project", "api_key"
        )
        if self.request.query_params.get("unread") in ("true", "1"):
            rows = rows.filter(read_at__isnull=True)
        return rows

    @extend_schema(
        tags=["notifications"],
        parameters=[OpenApiParameter("unread", bool, description="Only the ones not read yet.")],
    )
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)


def _unread(user) -> int:
    return visible_to(user).filter(read_at__isnull=True).count()


class UnreadView(InboxView, APIView):
    @extend_schema(tags=["notifications"], responses=UnreadSerializer)
    def get(self, request):
        return Response({"unread": _unread(request.user)})


class MarkReadView(InboxView, APIView):
    """Mark some (``ids``) or all of my notifications read; answers how many are left."""

    @extend_schema(tags=["notifications"], request=MarkReadSerializer, responses=UnreadSerializer)
    def post(self, request):
        payload = MarkReadSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        rows = visible_to(request.user).filter(read_at__isnull=True)
        if "ids" in payload.validated_data:
            rows = rows.filter(pk__in=payload.validated_data["ids"])
        rows.update(read_at=timezone.now())
        return Response({"unread": _unread(request.user)})
