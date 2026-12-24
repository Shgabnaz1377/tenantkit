from rest_framework import serializers

from .models import Comment, Project


class ProjectSerializer(serializers.ModelSerializer):
    owner = serializers.CharField(source="owner.username", read_only=True, default=None)
    is_overdue = serializers.SerializerMethodField(
        help_text="Still active and its due date has passed (by the server's date)."
    )

    class Meta:
        model = Project
        fields = [
            "id",
            "name",
            "description",
            "status",
            "due_on",
            "is_overdue",
            "owner",
            "created_at",
            "updated_at",
            "deleted_at",
            "version",
        ]
        read_only_fields = [
            "id",
            "is_overdue",
            "owner",
            "created_at",
            "updated_at",
            "deleted_at",
            "version",
        ]

    def get_is_overdue(self, project) -> bool:
        return project.is_overdue

    def validate_name(self, value: str) -> str:
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Name cannot be blank.")
        # Project.objects is already scoped to the active tenant.
        clash = Project.objects.filter(name__iexact=value, deleted_at__isnull=True)
        if self.instance is not None:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError("A project with this name already exists.")
        return value


class TrashedProjectSerializer(ProjectSerializer):
    deleted_by = serializers.CharField(source="deleted_by.username", read_only=True, default=None)
    purge_at = serializers.SerializerMethodField(help_text="When it will be deleted for good.")

    class Meta(ProjectSerializer.Meta):
        fields = [*ProjectSerializer.Meta.fields, "deleted_by", "purge_at"]
        read_only_fields = fields

    def get_purge_at(self, project) -> str:
        from datetime import timedelta

        from django.conf import settings

        return (project.deleted_at + timedelta(days=settings.PROJECT_TRASH_DAYS)).isoformat()


class OwnerSerializer(serializers.Serializer):
    user = serializers.CharField(
        max_length=150, help_text="Username of the new owner: an active member of the tenant."
    )


class RestoreSerializer(serializers.Serializer):
    name = serializers.CharField(
        max_length=200, required=False, help_text="Restore under this name instead."
    )

    def validate_name(self, value: str) -> str:
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Name cannot be blank.")
        return value


BULK_MAX = 100


class BulkSerializer(serializers.Serializer):
    """One change to many projects: all of them, or none."""

    ACTIONS = ["set_status", "trash", "restore", "set_owner"]

    ids = serializers.ListField(
        # Bounded by the id column (64-bit), so a huge number is a 400, not a database error.
        child=serializers.IntegerField(min_value=1, max_value=2**63 - 1),
        min_length=1,
        max_length=BULK_MAX,
    )
    action = serializers.ChoiceField(choices=ACTIONS)
    status = serializers.ChoiceField(
        choices=Project.Status.choices, required=False, help_text="For set_status."
    )
    user = serializers.CharField(
        max_length=150,
        required=False,
        help_text="For set_owner: username of an active member to give them to.",
    )

    def validate_ids(self, value: list[int]) -> list[int]:
        return sorted(set(value))

    def validate(self, attrs):
        if attrs["action"] == "set_status" and "status" not in attrs:
            raise serializers.ValidationError({"status": ["Say which status to set."]})
        if attrs["action"] == "set_owner" and not attrs.get("user", "").strip():
            raise serializers.ValidationError({"user": ["Say who to give them to."]})
        return attrs


class BulkResultSerializer(serializers.Serializer):
    results = ProjectSerializer(many=True)


class ImportSerializer(serializers.Serializer):
    csv = serializers.CharField(
        trim_whitespace=False,
        help_text=(
            "CSV text with a header row: name (required), description, status, due_on (YYYY-MM-DD)."
        ),
    )
    dry_run = serializers.BooleanField(
        default=False, help_text="Check every row and say what would be made; make nothing."
    )


class ImportRowSerializer(serializers.Serializer):
    line = serializers.IntegerField(help_text="Line in the file (the header is line 1).")
    name = serializers.CharField()
    description = serializers.CharField()
    status = serializers.CharField()
    due_on = serializers.CharField(help_text="As written in the file; empty for none.")
    errors = serializers.ListField(child=serializers.CharField())


class ImportResultSerializer(serializers.Serializer):
    dry_run = serializers.BooleanField()
    created = serializers.IntegerField(help_text="Projects made (0 on a dry run).")
    rows = ImportRowSerializer(many=True)


class CommentSerializer(serializers.ModelSerializer):
    author = serializers.CharField(source="author_username", read_only=True)
    is_yours = serializers.SerializerMethodField(help_text="The caller wrote it (and may edit it).")
    can_delete = serializers.SerializerMethodField(
        help_text="The caller may delete it: its author, or a tenant owner or admin."
    )
    body = serializers.CharField(max_length=5000, trim_whitespace=True)

    class Meta:
        model = Comment
        fields = ["id", "author", "body", "created_at", "edited_at", "is_yours", "can_delete"]
        read_only_fields = ["id", "author", "created_at", "edited_at", "is_yours", "can_delete"]

    def _request(self):
        return self.context.get("request")

    def get_is_yours(self, comment) -> bool:
        request = self._request()
        return bool(request and comment.author_id == request.user.pk)

    def get_can_delete(self, comment) -> bool:
        request = self._request()
        membership = getattr(request, "membership", None) if request else None
        return self.get_is_yours(comment) or bool(membership and membership.can_manage)
