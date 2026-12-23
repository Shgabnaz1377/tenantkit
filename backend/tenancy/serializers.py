from rest_framework import serializers

from .models import Membership, Tenant, TenantTheme
from .validators import http_url_validator


class TenantThemeSerializer(serializers.ModelSerializer):
    tenant = serializers.SlugRelatedField(slug_field="slug", read_only=True)
    tenant_name = serializers.CharField(source="tenant.name", read_only=True)

    class Meta:
        model = TenantTheme
        fields = [
            "tenant",
            "tenant_name",
            "primary_color",
            "secondary_color",
            "background_color",
            "text_color",
            "logo_url",
            "font_family",
            "updated_at",
        ]
        read_only_fields = ["updated_at"]
        # DRF drops model-level URLValidators in favour of its own (which allows ftp://).
        extra_kwargs = {"logo_url": {"validators": [http_url_validator]}}

    def validate(self, attrs):
        # Store colours in one canonical form so clients can compare them.
        for field in ("primary_color", "secondary_color", "background_color", "text_color"):
            if field in attrs:
                attrs[field] = attrs[field].upper()
        return attrs


class MembershipTenantSerializer(serializers.ModelSerializer):
    """A tenant as seen by one of its members (used by the tenant switcher)."""

    slug = serializers.CharField(source="tenant.slug")
    name = serializers.CharField(source="tenant.name")
    onboarded = serializers.SerializerMethodField()

    class Meta:
        model = Membership
        fields = ["slug", "name", "role", "onboarded"]

    def get_onboarded(self, obj) -> bool:
        return obj.tenant.onboarded_at is not None


class TenantCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = Tenant
        fields = ["slug", "name"]


class MemberSerializer(serializers.ModelSerializer):
    """A membership as seen from inside the tenant (the Members page)."""

    user_id = serializers.IntegerField(source="user.pk", read_only=True)
    username = serializers.CharField(source="user.username", read_only=True)
    email = serializers.EmailField(source="user.email", read_only=True)
    joined_at = serializers.DateTimeField(source="created_at", read_only=True)

    class Meta:
        model = Membership
        fields = ["id", "user_id", "username", "email", "role", "joined_at"]


class MemberAddSerializer(serializers.Serializer):
    user = serializers.CharField(max_length=254, help_text="Username or email of an existing user.")
    role = serializers.ChoiceField(choices=Membership.Role.choices, default=Membership.Role.MEMBER)


class MemberRoleSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=Membership.Role.choices)
