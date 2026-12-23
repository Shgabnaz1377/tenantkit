from rest_framework import serializers

from .models import Notification


class NotificationTenantSerializer(serializers.Serializer):
    slug = serializers.CharField()
    name = serializers.CharField()


class NotificationSerializer(serializers.ModelSerializer):
    tenant = NotificationTenantSerializer(allow_null=True, read_only=True)
    actor = serializers.CharField(source="actor_username", read_only=True)
    read = serializers.SerializerMethodField()

    class Meta:
        model = Notification
        fields = ["id", "kind", "tenant", "actor", "data", "created_at", "read"]
        read_only_fields = fields

    def get_read(self, obj) -> bool:
        return obj.read_at is not None


class UnreadSerializer(serializers.Serializer):
    unread = serializers.IntegerField()


class MarkReadSerializer(serializers.Serializer):
    ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1, max_value=2**63 - 1),
        required=False,
        max_length=200,
        help_text="Leave out to mark every notification read.",
    )
