from django.apps import AppConfig


class AccountsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "accounts"

    def ready(self) -> None:
        from tenancy.signals import account_export

        from . import (
            schema,  # noqa: F401  (registers the OpenAPI auth extension)
            sessions,
        )
        from .emails import export_section

        account_export.connect(export_section, dispatch_uid="accounts.export")
        account_export.connect(sessions.export_section, dispatch_uid="accounts.export_devices")
