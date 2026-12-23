from rest_framework import serializers

from .models import Notification


class NotificationTenantSerializer(serializers.Serializer):
    slug = serializers.CharField()
    name = serializers.CharField()


class NotificationSerializer(serializers.ModelSerializer):
    tenant = NotificationTenantSerializer(allow_null=True, read_only=True)
    actor = serializers.CharField(source="actor_username", read_only=True)
    read = serializers.SerializerMethodField()
    data = serializers.SerializerMethodField()

    class Meta:
        model = Notification
        fields = ["id", "kind", "tenant", "actor", "data", "created_at", "read"]
        read_only_fields = fields

    def get_read(self, obj) -> bool:
        return obj.read_at is not None

    def get_data(self, obj) -> dict:
        data = dict(obj.data)
        comment = obj.comment
        if comment is not None:  # As it is now: renamed, edited.
            body = comment.body
            data.update(
                project=comment.project_id,
                project_name=comment.project.name,
                excerpt=body if len(body) <= 140 else body[:140] + "…",
            )
        return data


class UnreadSerializer(serializers.Serializer):
    unread = serializers.IntegerField()


class MarkReadSerializer(serializers.Serializer):
    ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1, max_value=2**63 - 1),
        required=False,
        max_length=200,
        help_text="Leave out to mark every notification read.",
    )
