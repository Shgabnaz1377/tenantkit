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
        project = obj.project
        if project is not None:  # As it is now: renamed, date moved.
            data.update(
                project=project.pk,
                project_name=project.name,
                due_on=project.due_on.isoformat() if project.due_on else None,
                is_overdue=project.is_overdue,
            )
        api_key = obj.api_key
        if api_key is not None:
            data.update(
                name=api_key.name,
                expires_at=api_key.expires_at.isoformat() if api_key.expires_at else None,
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
