from rest_framework import serializers

from audit.models import AuditEvent

from . import net
from .models import Delivery, Endpoint

EVENT_TYPES = AuditEvent.Action.values


class EndpointSerializer(serializers.ModelSerializer):
    events = serializers.ListField(
        child=serializers.ChoiceField(choices=EVENT_TYPES),
        required=False,
        allow_empty=True,
        max_length=len(EVENT_TYPES),
        help_text="Audit actions to send. Empty (the default) sends every action.",
    )

    class Meta:
        model = Endpoint
        fields = [
            "id",
            "url",
            "description",
            "events",
            "is_active",
            "failure_streak",
            "disabled_at",
            "created_at",
        ]
        read_only_fields = ["id", "failure_streak", "disabled_at", "created_at"]

    def validate_url(self, value: str) -> str:
        try:
            net.check_url(value)
        except net.BlockedURL as exc:
            raise serializers.ValidationError(str(exc)) from None
        return value

    def validate_events(self, value: list[str]) -> list[str]:
        return sorted(set(value))


class CreatedEndpointSerializer(EndpointSerializer):
    secret = serializers.CharField(
        read_only=True, help_text="Signs every request. Shown only now: store it safely."
    )

    class Meta(EndpointSerializer.Meta):
        fields = [*EndpointSerializer.Meta.fields, "secret"]


class SecretSerializer(serializers.Serializer):
    secret = serializers.CharField(read_only=True)


class EventTypeSerializer(serializers.Serializer):
    value = serializers.CharField()
    label = serializers.CharField()


class DeliverySerializer(serializers.ModelSerializer):
    class Meta:
        model = Delivery
        fields = [
            "id",
            "event_id",
            "event_type",
            "status",
            "attempts",
            "response_status",
            "response_body",
            "error",
            "duration_ms",
            "created_at",
            "last_attempt_at",
            "next_attempt_at",
            "payload",
        ]
        read_only_fields = fields
