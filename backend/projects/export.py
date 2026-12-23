"""Export sections for projects (see tenancy/export.py)."""

from .models import Project


def _row(project):
    return {
        "name": project.name,
        "description": project.description,
        "status": project.status,
        "owner": project.owner.get_username() if project.owner else None,
        "created_at": project.created_at.isoformat(),
        "updated_at": project.updated_at.isoformat(),
        "deleted_at": project.deleted_at.isoformat() if project.deleted_at else None,
    }


def tenant_section(sender, tenant, **kwargs):
    """``tenant_export`` receiver: every project in the tenant."""
    projects = Project.objects.select_related("owner").order_by("created_at", "id")
    return "projects", [_row(p) for p in projects]


def account_section(sender, user, tenant_ids, **kwargs):
    """``account_export`` receiver: projects this user owns, in their tenants."""
    projects = (
        Project.all_tenants.filter(owner=user, tenant_id__in=tenant_ids)
        .select_related("owner", "tenant")
        .order_by("created_at", "id")
    )
    return "projects_owned", [{"tenant": p.tenant.slug, **_row(p)} for p in projects]
