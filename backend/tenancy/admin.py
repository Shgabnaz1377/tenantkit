from django import forms
from django.conf import settings
from django.contrib import admin, messages

from . import plans
from .models import Membership, Tenant, TenantTheme


def _state(tenant) -> str:
    """What the API may change on a tenant while its admin page is open."""
    return f"{tenant.is_active}|{tenant.require_two_factor}"


class TenantForm(forms.ModelForm):
    plan = forms.ChoiceField(choices=())
    # As the page showed it: Django compares the POST with the row as it is at save
    # time, so a stale "active" ticked on a page opened before an owner closed the
    # tenant would count as a change, and reopen it.
    opened_as = forms.CharField(widget=forms.HiddenInput, required=False)

    class Meta:
        model = Tenant
        fields = "__all__"  # noqa: DJ007

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        choices = [(name, p.get("label", name)) for name, p in settings.PLANS.items()]
        current = self.instance.plan if self.instance.pk else None
        if current and current not in settings.PLANS:
            choices.append((current, f"{current} (no longer defined)"))
        self.fields["plan"].choices = choices
        self.fields["plan"].initial = current or settings.DEFAULT_PLAN
        if self.instance.pk:
            self.fields["opened_as"].initial = _state(self.instance)

    def clean(self):
        cleaned = super().clean()
        opened_as = cleaned.get("opened_as")
        if self.instance.pk and opened_as and opened_as != _state(self.instance):
            raise forms.ValidationError(
                "This tenant was closed, reopened or had its two-factor rule changed "
                "since this page was opened. Reload the page and make your change again."
            )
        return cleaned


def _withdraw(request, membership, **why):
    """Withdraw the invitations ``membership``'s user may no longer send, now that an
    operator changed or removed it here. The API's role changes and removals do the
    same, or those would hold seats and show as pending though nobody could accept
    them."""
    from .context import no_tenant
    from .members import withdraw_unbacked_invitations

    with no_tenant():
        withdraw_unbacked_invitations(
            membership.tenant, membership.user, actor=request.user, by_operator=True, **why
        )


def _as_stored(membership):
    """The row as the database has it, before an edit is saved (None if new)."""
    if membership.pk is None:
        return None
    return Membership.objects.select_related("tenant", "user").filter(pk=membership.pk).first()


def _withdraw_changed(request, membership, before):
    """After an edit of ``membership`` (``before`` as stored until then): withdraw
    for it, and for the person and tenant it belonged to if it was moved."""
    _withdraw(request, membership, role_changed=True)
    if before is not None and (before.user_id, before.tenant_id) != (
        membership.user_id,
        membership.tenant_id,
    ):
        _withdraw(request, before, member_left=True)


class MembershipInline(admin.TabularInline):
    model = Membership
    extra = 0
    autocomplete_fields = ["user"]


class TenantThemeInline(admin.StackedInline):
    model = TenantTheme
    can_delete = False


@admin.register(Tenant)
class TenantAdmin(admin.ModelAdmin):
    form = TenantForm
    list_display = ["slug", "name", "plan", "is_active", "closed_at", "created_at", "onboarded_at"]
    list_filter = ["is_active", "plan"]
    search_fields = ["slug", "name"]
    readonly_fields = ["created_at", "onboarded_at", "closed_at"]
    inlines = [TenantThemeInline, MembershipInline]

    def save_model(self, request, obj, form, change):
        if not change:
            super().save_model(request, obj, form, change)
            return
        # Only the fields changed on this page: the rest of the form is as the row
        # was when the page opened, and writing it back would undo what the API
        # changed meanwhile (an owner closing the tenant, requiring two-factor).
        fields = [name for name in form.changed_data if name not in ("plan", "opened_as")]
        if fields:
            obj.save(update_fields=fields)
        if "plan" in form.changed_data:
            plans.change_plan(obj, obj.plan, actor=request.user)  # Audited, signalled.

    def save_formset(self, request, form, formset, change):
        is_members = formset.model is Membership
        # Read before the save: a row's person can be changed too.
        before = {}
        if is_members:
            for row in formset.forms:
                stored = _as_stored(row.instance)
                if stored is not None:
                    # By the object, not its id: a delete clears the id.
                    before[id(row.instance)] = stored
        super().save_formset(request, form, formset, change)
        if is_members:
            for membership, _ in formset.changed_objects:
                _withdraw_changed(request, membership, before.get(id(membership)))
            for membership in formset.deleted_objects:
                # As stored: the row's person may have been edited in the same go.
                _withdraw(request, before.get(id(membership), membership), member_left=True)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        tenant = form.instance
        members = Membership.objects.filter(tenant=tenant)
        if tenant.is_active and members.exists() and not members.filter(role="owner").exists():
            # Reopened after its only owner deleted their account, say: nobody here
            # could manage it, nor close or export it.
            messages.warning(
                request,
                f"{tenant.slug} is active but has no owner. Make one of its members an owner.",
            )


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    list_display = ["user", "tenant", "role", "created_at"]
    list_filter = ["role", "tenant"]
    search_fields = ["user__username", "tenant__slug"]

    def save_model(self, request, obj, form, change):
        before = _as_stored(obj) if change else None
        super().save_model(request, obj, form, change)
        if change:
            _withdraw_changed(request, obj, before)

    def delete_model(self, request, obj):
        super().delete_model(request, obj)
        _withdraw(request, obj, member_left=True)

    def delete_queryset(self, request, queryset):
        removed = list(queryset.select_related("tenant", "user"))
        super().delete_queryset(request, queryset)
        for membership in removed:
            _withdraw(request, membership, member_left=True)
