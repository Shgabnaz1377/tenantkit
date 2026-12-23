from django.apps import AppConfig


class ApiKeysConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apikeys"
    verbose_name = "API keys"

    def ready(self) -> None:
        from accounts.signals import all_sessions_ended
        from tenancy.signals import account_export, tenant_export

        from . import export, schema  # noqa: F401  (schema registers the OpenAPI extension)

        tenant_export.connect(export.tenant_section, dispatch_uid="apikeys.export")
        account_export.connect(export.account_section, dispatch_uid="apikeys.export")
        all_sessions_ended.connect(_revoke_all, dispatch_uid="apikeys.revoke_all")


def _revoke_all(sender, user_id, **kwargs):
    from .models import ApiKey

    ApiKey.all_tenants.filter(user_id=user_id).delete()
