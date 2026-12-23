from django.apps import AppConfig


class AuditConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "audit"
    verbose_name = "Audit log"

    def ready(self) -> None:
        from tenancy.signals import account_export, tenant_export

        from . import export

        tenant_export.connect(export.tenant_section, dispatch_uid="audit.export")
        account_export.connect(export.account_section, dispatch_uid="audit.export")
