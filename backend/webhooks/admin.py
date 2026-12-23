from django.contrib import admin

from .models import Delivery, Endpoint


@admin.register(Endpoint)
class EndpointAdmin(admin.ModelAdmin):
    list_display = ["url", "tenant", "is_active", "failure_streak", "created_at"]
    list_filter = ["is_active"]
    search_fields = ["url", "tenant__slug"]
    exclude = ["secret"]
    readonly_fields = ["tenant", "created_by", "failure_streak", "disabled_at", "created_at"]

    def get_queryset(self, request):
        return Endpoint.all_tenants.select_related("tenant")

    def has_add_permission(self, request):
        return False  # Made in the app, which shows the secret once.

    def save_model(self, request, obj, form, change):
        from . import dispatch

        if "is_active" in form.changed_data:
            if obj.is_active:  # Turned back on: a fresh start, as in the app.
                obj.failure_streak, obj.disabled_at = 0, None
            else:
                dispatch.stop_pending(obj, "The webhook was turned off.")
        super().save_model(request, obj, form, change)


@admin.register(Delivery)
class DeliveryAdmin(admin.ModelAdmin):
    list_display = ["event_type", "endpoint", "status", "attempts", "response_status", "created_at"]
    list_filter = ["status"]
    search_fields = ["event_id", "endpoint__url"]

    def get_queryset(self, request):
        return Delivery.all_tenants.select_related("endpoint")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
