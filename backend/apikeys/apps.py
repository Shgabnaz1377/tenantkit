from django.apps import AppConfig


class ApiKeysConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apikeys"
    verbose_name = "API keys"

    def ready(self) -> None:
        from tenancy.signals import account_export, tenant_export

        from . import export, schema  # noqa: F401  (schema registers the OpenAPI extension)

        tenant_export.connect(export.tenant_section, dispatch_uid="apikeys.export")
        account_export.connect(export.account_section, dispatch_uid="apikeys.export")
