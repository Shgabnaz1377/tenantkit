from .models import Project

WELCOME_PROJECT = "Welcome to tenantkit"
WELCOME_DESCRIPTION = (
    "This project was created by the onboarding task. Everything you see on this "
    "page belongs to the current tenant only: switch tenant to see different data."
)


def seed_welcome_project(sender, tenant, **kwargs) -> None:
    """``tenant_onboarding`` receiver. Runs with ``tenant`` active."""
    Project.objects.get_or_create(
        name=WELCOME_PROJECT, defaults={"description": WELCOME_DESCRIPTION}
    )
