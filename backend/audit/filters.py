"""Query-string filters for the audit log, shared by the list and the CSV download."""

from django.db.models import QuerySet
from rest_framework import serializers

from .models import AuditEvent


class AuditFilterSerializer(serializers.Serializer):
    action = serializers.ChoiceField(
        choices=AuditEvent.Action.choices, required=False, help_text="Only this action."
    )
    actor = serializers.CharField(
        required=False, max_length=150, help_text="Only events by this username (any case)."
    )
    since = serializers.DateTimeField(required=False, help_text="At or after this time.")
    before = serializers.DateTimeField(required=False, help_text="Strictly before this time.")

    def validate(self, attrs):
        since, before = attrs.get("since"), attrs.get("before")
        if since and before and since >= before:
            raise serializers.ValidationError({"before": "Must be later than since."})
        return attrs


def filter_events(queryset: QuerySet, params) -> QuerySet:
    """Apply the filters in ``params`` (a QueryDict); bad values answer 400."""
    serializer = AuditFilterSerializer(data={k: v for k, v in params.items() if v != ""})
    serializer.is_valid(raise_exception=True)
    wanted = serializer.validated_data
    if "action" in wanted:
        queryset = queryset.filter(action=wanted["action"])
    if "actor" in wanted:
        queryset = queryset.filter(actor_username__iexact=wanted["actor"])
    if "since" in wanted:
        queryset = queryset.filter(created_at__gte=wanted["since"])
    if "before" in wanted:
        queryset = queryset.filter(created_at__lt=wanted["before"])
    return queryset
