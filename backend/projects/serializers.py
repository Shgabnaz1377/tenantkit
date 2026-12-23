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
