"""Export sections for projects (see tenancy/export.py)."""

from .models import Comment, Project


def _row(project):
    return {
        "name": project.name,
        "description": project.description,
        "status": project.status,
        "due_on": project.due_on.isoformat() if project.due_on else None,
        "owner": project.owner.get_username() if project.owner else None,
        "created_at": project.created_at.isoformat(),
        "updated_at": project.updated_at.isoformat(),
        "deleted_at": project.deleted_at.isoformat() if project.deleted_at else None,
    }


def tenant_section(sender, tenant, **kwargs):
    """``tenant_export`` receiver: every project in the tenant."""
    projects = Project.objects.select_related("owner").order_by("created_at", "id")
    return "projects", [_row(p) for p in projects]


def _comment(comment):
    return {
        "project": comment.project.name,
        "author": comment.author_username,
        "body": comment.body,
        "created_at": comment.created_at.isoformat(),
        "edited_at": comment.edited_at.isoformat() if comment.edited_at else None,
    }


def tenant_comments(sender, tenant, **kwargs):
    """``tenant_export`` receiver: every comment, by project."""
    comments = Comment.objects.select_related("project").order_by("project_id", "id")
    return "comments", [_comment(c) for c in comments]


def account_comments(sender, user, tenant_ids, **kwargs):
    """``account_export`` receiver: comments this user wrote, in their tenants."""
    comments = (
        Comment.all_tenants.filter(author=user, tenant_id__in=tenant_ids)
        .select_related("project", "tenant")
        .order_by("id")
    )
    return "comments_written", [{"tenant": c.tenant.slug, **_comment(c)} for c in comments]


def account_section(sender, user, tenant_ids, **kwargs):
    """``account_export`` receiver: projects this user owns, in their tenants."""
    projects = (
        Project.all_tenants.filter(owner=user, tenant_id__in=tenant_ids)
        .select_related("owner", "tenant")
        .order_by("created_at", "id")
    )
    return "projects_owned", [{"tenant": p.tenant.slug, **_row(p)} for p in projects]
