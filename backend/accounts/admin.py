from django.contrib import admin

from .models import TwoFactor


@admin.register(TwoFactor)
class TwoFactorAdmin(admin.ModelAdmin):
    """Lets an operator reset two-factor for someone who lost their phone and their
    recovery codes: deleting the row turns it off (check who is asking first)."""

    list_display = ["user", "confirmed_at"]
    search_fields = ["user__username", "user__email"]
    fields = ["user", "confirmed_at"]  # Never show the secret.
    readonly_fields = fields

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def delete_model(self, request, obj):
        self._reset(obj.user)

    def delete_queryset(self, request, queryset):
        for device in queryset.select_related("user"):
            self._reset(device.user)

    @staticmethod
    def _reset(user):
        from .notices import notify
        from .two_factor import disable, is_enabled

        was_on = is_enabled(user)  # Not for a setup that was never confirmed.
        disable(user)
        if was_on:
            notify(user, "two_factor_disabled")
