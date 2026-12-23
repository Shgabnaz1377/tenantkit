from rest_framework import serializers

from .models import Project


class ProjectSerializer(serializers.ModelSerializer):
    owner = serializers.CharField(source="owner.username", read_only=True, default=None)

    class Meta:
        model = Project
        fields = [
            "id",
            "name",
            "description",
            "status",
            "owner",
            "created_at",
            "updated_at",
            "deleted_at",
            "version",
        ]
        read_only_fields = ["id", "owner", "created_at", "updated_at", "deleted_at", "version"]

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

    ACTIONS = ["set_status", "trash", "restore"]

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

    def validate_ids(self, value: list[int]) -> list[int]:
        return sorted(set(value))

    def validate(self, attrs):
        if attrs["action"] == "set_status" and "status" not in attrs:
            raise serializers.ValidationError({"status": ["Say which status to set."]})
        return attrs


class BulkResultSerializer(serializers.Serializer):
    results = ProjectSerializer(many=True)


class ImportSerializer(serializers.Serializer):
    csv = serializers.CharField(
        trim_whitespace=False,
        help_text="CSV text with a header row: name (required), description, status.",
    )
    dry_run = serializers.BooleanField(
        default=False, help_text="Check every row and say what would be made; make nothing."
    )


class ImportRowSerializer(serializers.Serializer):
    line = serializers.IntegerField(help_text="Line in the file (the header is line 1).")
    name = serializers.CharField()
    description = serializers.CharField()
    status = serializers.CharField()
    errors = serializers.ListField(child=serializers.CharField())


class ImportResultSerializer(serializers.Serializer):
    dry_run = serializers.BooleanField()
    created = serializers.IntegerField(help_text="Projects made (0 on a dry run).")
    rows = ImportRowSerializer(many=True)
