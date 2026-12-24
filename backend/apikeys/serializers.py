from rest_framework import serializers

from .models import ApiKey


class ApiKeySerializer(serializers.ModelSerializer):
    owner = serializers.CharField(source="user.username", read_only=True)
    is_yours = serializers.SerializerMethodField()

    class Meta:
        model = ApiKey
        fields = [
            "id",
            "name",
            "prefix",
            "read_only",
            "owner",
            "is_yours",
            "created_at",
            "last_used_at",
            "expires_at",
        ]
        read_only_fields = fields

    def get_is_yours(self, api_key) -> bool:
        return api_key.user_id == self.context["request"].user.pk


class CreateApiKeySerializer(serializers.Serializer):
    name = serializers.CharField(max_length=100)
    read_only = serializers.BooleanField(default=True)
    expires_in_days = serializers.IntegerField(
        min_value=1, max_value=365, required=False, allow_null=True, help_text="Empty: no expiry."
    )


class RenameApiKeySerializer(serializers.Serializer):
    name = serializers.CharField(max_length=100)


class CreatedApiKeySerializer(ApiKeySerializer):
    key = serializers.CharField(help_text="Shown only now. Store it somewhere safe.")

    class Meta(ApiKeySerializer.Meta):
        fields = [*ApiKeySerializer.Meta.fields, "key"]
        read_only_fields = fields
