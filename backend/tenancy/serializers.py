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
