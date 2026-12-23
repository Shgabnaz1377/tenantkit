from django.conf import settings
from django.db import models

from .context import CrossTenantWriteError, TenantNotSetError, get_current_tenant
from .validators import (
    font_family_validator,
    hex_color_validator,
    http_url_validator,
    validate_tenant_slug,
)


def default_plan() -> str:
    return settings.DEFAULT_PLAN


class Tenant(models.Model):
    slug = models.SlugField(max_length=50, unique=True, validators=[validate_tenant_slug])
    name = models.CharField(max_length=120)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    onboarded_at = models.DateTimeField(null=True, blank=True)
    # Set when an owner closes the tenant; its data is purged TENANT_PURGE_AFTER_DAYS later.
    closed_at = models.DateTimeField(null=True, blank=True)
    # A key of settings.PLANS (see tenancy/plans.py). Not a choices field, so
    # editing the plans needs no migration.
    plan = models.CharField(max_length=30, default=default_plan)
    # Members without two-factor sign-in can't open the tenant until they turn it on.
    require_two_factor = models.BooleanField(default=False)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name

    def save(self, *args, **kwargs):
        # Reopening a closed tenant (ticking is_active in the admin) cancels the purge.
        # Without this, deactivating it again later would purge it at once.
        if self.is_active and self.closed_at is not None:
            self.closed_at = None
            if kwargs.get("update_fields") is not None:
                kwargs["update_fields"] = {*kwargs["update_fields"], "closed_at"}
        super().save(*args, **kwargs)


class Membership(models.Model):
    class Role(models.TextChoices):
        OWNER = "owner", "Owner"
        ADMIN = "admin", "Admin"
        MEMBER = "member", "Member"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="memberships"
    )
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="memberships")
    role = models.CharField(max_length=10, choices=Role.choices, default=Role.MEMBER)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "tenant"], name="unique_membership"),
        ]
        ordering = ["created_at", "id"]

    def __str__(self) -> str:
        return f"{self.user} @ {self.tenant.slug} ({self.role})"

    @property
    def can_manage(self) -> bool:
        return self.role in {self.Role.OWNER, self.Role.ADMIN}


class TenantTheme(models.Model):
    """Branding for a tenant. Public: the login page needs it before anyone signs in."""

    tenant = models.OneToOneField(Tenant, on_delete=models.CASCADE, related_name="theme")
    primary_color = models.CharField(
        max_length=7, default="#4F46E5", validators=[hex_color_validator]
    )
    secondary_color = models.CharField(
        max_length=7, default="#0EA5E9", validators=[hex_color_validator]
    )
    background_color = models.CharField(
        max_length=7, default="#FFFFFF", validators=[hex_color_validator]
    )
    text_color = models.CharField(max_length=7, default="#111827", validators=[hex_color_validator])
    logo_url = models.URLField(max_length=500, blank=True, validators=[http_url_validator])
    font_family = models.CharField(
        max_length=120,
        default="Inter, system-ui, sans-serif",
        validators=[font_family_validator],
    )
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"Theme for {self.tenant.slug}"


# --- Tenant-scoped data ------------------------------------------------------


class TenantScopedQuerySet(models.QuerySet):
    def for_tenant(self, tenant: Tenant) -> "TenantScopedQuerySet":
        return self.filter(tenant=tenant)


class TenantScopedManager(models.Manager.from_queryset(TenantScopedQuerySet)):
    """Default manager: always filtered to the active tenant, fails closed without one."""

    def get_queryset(self):
        tenant = get_current_tenant()
        if tenant is None:
            raise TenantNotSetError(
                f"{self.model.__name__}.objects used without an active tenant. "
                "Use tenant_context(tenant), or the `all_tenants` manager on purpose."
            )
        return super().get_queryset().filter(tenant=tenant)

    def bulk_create(self, objs, *args, **kwargs):
        # bulk_create() skips Model.save(), so apply the same tenant rules here.
        tenant = get_current_tenant()
        if tenant is None:
            raise TenantNotSetError(
                f"{self.model.__name__}.objects.bulk_create() used without an active tenant."
            )
        objs = list(objs)
        for obj in objs:
            if obj.tenant_id is None:
                obj.tenant = tenant
            elif obj.tenant_id != tenant.pk:
                raise CrossTenantWriteError(
                    f"bulk_create() got a {self.model.__name__} for tenant {obj.tenant_id} "
                    f"while tenant {tenant.pk} is active."
                )
        return super().bulk_create(objs, *args, **kwargs)


class UnscopedManager(models.Manager.from_queryset(TenantScopedQuerySet)):
    """Explicit opt-out for admin, maintenance tasks and migrations."""


class TenantScopedModel(models.Model):
    tenant = models.ForeignKey(
        Tenant, on_delete=models.CASCADE, related_name="+", editable=False, db_index=True
    )

    objects = TenantScopedManager()
    all_tenants = UnscopedManager()

    class Meta:
        abstract = True
        # Related-object access and other internals must not depend on request context.
        base_manager_name = "all_tenants"

    def save(self, *args, **kwargs):
        current = get_current_tenant()
        if self.tenant_id is None:
            if current is None:
                raise TenantNotSetError(
                    f"Cannot save {type(self).__name__} without a tenant or an active tenant."
                )
            self.tenant = current
        elif current is not None and self.tenant_id != current.pk:
            raise CrossTenantWriteError(
                f"{type(self).__name__} belongs to tenant {self.tenant_id}, "
                f"but tenant {current.pk} is active."
            )
        super().save(*args, **kwargs)


def _default_invitation_expiry():
    from datetime import timedelta

    from django.utils import timezone

    return timezone.now() + timedelta(days=settings.INVITATION_EXPIRY_DAYS)


class Invitation(TenantScopedModel):
    """An offer to join a tenant. Nobody becomes a member without accepting one.

    ``identifier`` is what the inviter typed (username or email) and is all
    the tenant's admins ever see. ``invitee`` is the account it resolved to,
    if any; it is never shown to the inviting side, so inviting can't be used
    to find out which accounts exist.
    """

    identifier = models.CharField(max_length=254)
    # SET_NULL, not CASCADE: if deleting the account removed the invitation,
    # the inviters would learn the identifier had been a real account.
    invitee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="tenant_invitations",
    )
    role = models.CharField(
        max_length=10, choices=Membership.Role.choices, default=Membership.Role.MEMBER
    )
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(default=_default_invitation_expiry)
    # Set when the invitee says no. The invitation then disappears for them but
    # stays "pending" for the tenant until it expires: removing it would tell the
    # inviters that the identifier belongs to a real account.
    declined_at = models.DateTimeField(null=True, blank=True)

    class Meta(TenantScopedModel.Meta):
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "identifier"], name="unique_pending_invitation_per_identifier"
            ),
        ]
        indexes = [models.Index(fields=["invitee", "expires_at"])]

    def __str__(self) -> str:
        return f"Invitation of {self.identifier} to {self.tenant_id} as {self.role}"

    @property
    def is_expired(self) -> bool:
        from django.utils import timezone

        return self.expires_at <= timezone.now()


# The roles a link can give: never owner.
INVITE_LINK_ROLES = [(Membership.Role.MEMBER, "Member"), (Membership.Role.ADMIN, "Admin")]


class InviteLink(TenantScopedModel):
    """A link anyone who has it can use to join the tenant, within limits.

    Admins make one to onboard a team without typing every address. Only a
    SHA-256 of the token is stored (it is 192 random bits, so no slow hash is
    needed); the link is shown once. A link gives at most the ``admin`` role,
    can be limited to a number of uses and to people whose confirmed email is
    at ``allowed_domain``, always expires, and stops when deleted. Joining
    through one takes a plan seat like any other member.
    """

    token_hash = models.CharField(max_length=64, unique=True)
    role = models.CharField(
        max_length=10,
        choices=INVITE_LINK_ROLES,
        default=Membership.Role.MEMBER,
    )
    max_uses = models.PositiveIntegerField(null=True, blank=True)
    uses = models.PositiveIntegerField(default=0)
    allowed_domain = models.CharField(max_length=253, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()

    class Meta(TenantScopedModel.Meta):
        ordering = ["-created_at", "-id"]

    def __str__(self) -> str:
        return f"Invite link to {self.tenant_id} as {self.role}"

    @property
    def is_usable(self) -> bool:
        from django.utils import timezone

        if self.expires_at <= timezone.now():
            return False
        return self.max_uses is None or self.uses < self.max_uses
