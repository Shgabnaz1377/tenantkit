from django.apps import AppConfig
from django.conf import settings
from django.core import checks


class WebhooksConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "webhooks"

    def ready(self) -> None:
        from audit.signals import event_recorded
        from tenancy.signals import tenant_export

        from . import dispatch, export

        event_recorded.connect(dispatch.on_event, dispatch_uid="webhooks.dispatch")
        tenant_export.connect(export.tenant_section, dispatch_uid="webhooks.export")


@checks.register(checks.Tags.security, deploy=True)
def check_webhook_settings(app_configs, **kwargs):
    problems = []
    for name in ("WEBHOOK_ALLOW_PRIVATE", "WEBHOOK_ALLOW_HTTP"):
        if getattr(settings, name):
            problems.append(
                checks.Warning(
                    f"{name} is on: tenant admins can point webhooks at "
                    + ("internal hosts." if name.endswith("PRIVATE") else "plain-http URLs."),
                    hint="Turn it off outside local development.",
                    id=f"webhooks.W00{1 if name.endswith('PRIVATE') else 2}",
                )
            )
    return problems
