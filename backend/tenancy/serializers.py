from rest_framework import serializers

from .models import INVITE_LINK_ROLES, Invitation, InviteLink, Membership, Tenant, TenantTheme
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
    requires_two_factor = serializers.BooleanField(
        source="tenant.require_two_factor",
        read_only=True,
        help_text="Members need two-factor sign-in on to open this tenant.",
    )

    class Meta:
        model = Membership
        fields = ["slug", "name", "role", "onboarded", "requires_two_factor"]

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
    email = serializers.SerializerMethodField(
        help_text="Shown to owners and admins, and on your own row; null otherwise."
    )
    joined_at = serializers.DateTimeField(source="created_at", read_only=True)
    is_active = serializers.BooleanField(
        source="user.is_active",
        read_only=True,
        help_text="The account is active. A deactivated one can't sign in or be mentioned.",
    )
    is_you = serializers.SerializerMethodField(help_text="This is the caller's own membership.")
    projects_owned = serializers.SerializerMethodField(
        help_text="Live projects in this tenant they own (not counting the trash)."
    )
    two_factor = serializers.SerializerMethodField(
        help_text="Two-factor sign-in is on. Shown to owners and admins only; null otherwise."
    )

    class Meta:
        model = Membership
        fields = [
            "id",
            "user_id",
            "username",
            "email",
            "role",
            "joined_at",
            "is_active",
            "is_you",
            "projects_owned",
            "two_factor",
        ]

    def get_projects_owned(self, obj) -> int:
        value = getattr(obj, "owned", None)
        if value is None:  # Not annotated (a single member, just changed): count.
            from projects.models import Project

            value = Project.all_tenants.filter(
                tenant_id=obj.tenant_id, owner_id=obj.user_id, deleted_at__isnull=True
            ).count()
        return value

    def get_email(self, obj) -> str | None:
        request = self.context.get("request")
        viewer = getattr(request, "membership", None) if request else None
        if viewer is None or not (viewer.can_manage or viewer.user_id == obj.user_id):
            return None
        return obj.user.email

    def get_two_factor(self, obj) -> bool | None:
        request = self.context.get("request")
        viewer = getattr(request, "membership", None) if request else None
        if viewer is None or not viewer.can_manage:
            return None
        value = getattr(obj, "has_two_factor", None)
        if value is None:  # Not annotated (a single member): ask.
            from accounts.two_factor import is_enabled

            value = is_enabled(obj.user)
        return value

    def get_is_you(self, obj) -> bool:
        request = self.context.get("request")
        return bool(request and obj.user_id == request.user.pk)


class InvitationCreateSerializer(serializers.Serializer):
    user = serializers.CharField(max_length=254, help_text="Username or email address.")
    role = serializers.ChoiceField(choices=Membership.Role.choices, default=Membership.Role.MEMBER)
    resend = serializers.BooleanField(
        default=False,
        help_text="Send a pending invitation again (``user`` as listed): it keeps the "
        "account it was matched to.",
    )


class InvitationSerializer(serializers.ModelSerializer):
    """An invitation as the inviting tenant sees it: never says if an account matched."""

    invited_by = serializers.CharField(source="invited_by.username", default=None)

    class Meta:
        model = Invitation
        fields = ["id", "identifier", "role", "invited_by", "created_at", "expires_at"]
        read_only_fields = fields


class MyInvitationSerializer(serializers.ModelSerializer):
    """An invitation as the invited person sees it."""

    tenant = serializers.CharField(source="tenant.slug")
    tenant_name = serializers.CharField(source="tenant.name")
    invited_by = serializers.CharField(source="invited_by.username", default=None)

    class Meta:
        model = Invitation
        fields = ["id", "tenant", "tenant_name", "role", "invited_by", "created_at", "expires_at"]
        read_only_fields = fields


class MemberRoleSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=Membership.Role.choices)


class CurrentTenantSerializer(serializers.Serializer):
    tenant = serializers.CharField(allow_null=True, help_text="Slug, or null on the main site.")
    name = serializers.CharField(allow_null=True)


class TenantSecuritySerializer(serializers.Serializer):
    require_two_factor = serializers.BooleanField(
        help_text="Members without two-factor sign-in can't open the tenant until they turn it on."
    )
    members_without_two_factor = serializers.IntegerField(read_only=True)


class TenantSecurityUpdateSerializer(serializers.Serializer):
    require_two_factor = serializers.BooleanField()
    code = serializers.CharField(
        max_length=32, help_text="From the owner's authenticator app, or a recovery code."
    )


class CloseTenantSerializer(serializers.Serializer):
    slug = serializers.CharField(help_text="The tenant's slug, typed again to confirm.")
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    code = serializers.CharField(
        max_length=32, required=False, allow_blank=True, help_text="Needed when two-factor is on."
    )
    refresh = serializers.CharField(
        required=False,
        write_only=True,
        help_text="This device's refresh token, revoked with the tenant: closing from the "
        "tenant's own address can't sign out afterwards, since the address stops working.",
    )


class ResourceUsageSerializer(serializers.Serializer):
    used = serializers.IntegerField()
    limit = serializers.IntegerField(allow_null=True, help_text="Null: unlimited.")


class UsageSerializer(serializers.Serializer):
    members = ResourceUsageSerializer(help_text="Members plus pending invitations.")
    projects = ResourceUsageSerializer()
    webhooks = ResourceUsageSerializer()


class PlanSerializer(serializers.Serializer):
    plan = serializers.CharField()
    label = serializers.CharField()
    usage = UsageSerializer()


class InviteLinkSerializer(serializers.ModelSerializer):
    created_by = serializers.CharField(source="created_by.username", default=None, read_only=True)
    usable = serializers.SerializerMethodField(
        help_text="Whether it works now: not expired or used up, and its maker may still "
        "make it (an owner, or an admin for a member link)."
    )

    class Meta:
        model = InviteLink
        fields = [
            "id",
            "role",
            "max_uses",
            "uses",
            "allowed_domain",
            "created_by",
            "created_at",
            "expires_at",
            "usable",
        ]
        read_only_fields = fields

    def get_usable(self, link) -> bool:
        # A link just made has its maker's say-so: only listed ones are annotated.
        return link.is_usable and getattr(link, "maker_entitled", True)


class CreatedInviteLinkSerializer(InviteLinkSerializer):
    url = serializers.CharField(read_only=True, help_text="The link to share. Shown only now.")

    class Meta(InviteLinkSerializer.Meta):
        fields = [*InviteLinkSerializer.Meta.fields, "url"]
        read_only_fields = fields


DOMAIN_RE = r"^@?(?=.{1,253}$)([a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,63}$"


class InviteLinkCreateSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=INVITE_LINK_ROLES, default=Membership.Role.MEMBER)
    expires_in_days = serializers.IntegerField(min_value=1, max_value=90, default=7)
    max_uses = serializers.IntegerField(
        min_value=1, max_value=1000, required=False, allow_null=True
    )
    allowed_domain = serializers.RegexField(
        DOMAIN_RE,
        required=False,
        allow_blank=True,
        default="",
        help_text="Only people with a confirmed email at this domain can join (e.g. acme.com).",
        error_messages={"invalid": "Enter a domain such as example.com."},
    )


class JoinPreviewSerializer(serializers.Serializer):
    tenant = serializers.CharField()
    tenant_name = serializers.CharField()
    role = serializers.CharField()
    allowed_domain = serializers.CharField()
