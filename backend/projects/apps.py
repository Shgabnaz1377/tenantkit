from django.apps import AppConfig


class ProjectsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "projects"

    def ready(self) -> None:
        from tenancy.signals import demo_seeding, tenant_onboarding

        from .onboarding import seed_demo_projects, seed_welcome_project

        tenant_onboarding.connect(seed_welcome_project, dispatch_uid="projects.seed_welcome")
        demo_seeding.connect(seed_demo_projects, dispatch_uid="projects.seed_demo")
