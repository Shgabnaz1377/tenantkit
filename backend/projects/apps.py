from django.apps import AppConfig


class ProjectsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "projects"

    def ready(self) -> None:
        from tenancy.signals import account_export, demo_seeding, tenant_export, tenant_onboarding

        from . import export
        from .onboarding import seed_demo_projects, seed_welcome_project

        tenant_onboarding.connect(seed_welcome_project, dispatch_uid="projects.seed_welcome")
        demo_seeding.connect(seed_demo_projects, dispatch_uid="projects.seed_demo")
        tenant_export.connect(export.tenant_section, dispatch_uid="projects.export")
        account_export.connect(export.account_section, dispatch_uid="projects.export")
        tenant_export.connect(export.tenant_comments, dispatch_uid="projects.export.comments")
        account_export.connect(export.account_comments, dispatch_uid="projects.export.comments")
