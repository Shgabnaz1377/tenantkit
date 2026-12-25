import logging
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from tenancy.context import tenant_context
from tenancy.models import Tenant

from .models import Project

logger = logging.getLogger(__name__)


@shared_task
def archive_stale_projects(days: int | None = None) -> dict[str, int]:
    """Periodic (Celery beat): archive projects that have been "done" for ``days`` days.

    Iterates tenant by tenant inside ``tenant_context`` so it uses the same
    scoped manager as the API instead of a cross-tenant bulk query.
    """
    days = settings.PROJECT_ARCHIVE_AFTER_DAYS if days is None else days
    now = timezone.now()
    cutoff = now - timedelta(days=days)
    archived: dict[str, int] = {}
    for tenant in Tenant.objects.filter(is_active=True).order_by("pk"):
        try:
            count = _archive_stale(tenant, cutoff, now)
        except Exception:
            # One bad tenant mustn't hold up everyone else's; the next run tries again.
            logger.exception("Could not archive stale projects in tenant %s", tenant.pk)
            continue
        if count:
            archived[tenant.slug] = count
    logger.info("Archived stale projects: %s", archived or "none")
    return archived


def _archive_stale(tenant, cutoff, now) -> int:
    from audit.log import Action, record

    with tenant_context(tenant), transaction.atomic():
        stale = (
            Project.objects.filter(
                status=Project.Status.DONE, updated_at__lt=cutoff, deleted_at__isnull=True
            )
            .order_by("pk")
            .select_for_update()
        )  # By pk, as bulk changes lock them.
        ids = list(stale.values_list("pk", flat=True))
        count = Project.objects.filter(pk__in=ids).update(
            status=Project.Status.ARCHIVED,
            updated_at=now,
            # A bulk update skips Project.save(), so bump the ETag here too.
            version=F("version") + 1,
        )
        # In each project's history, by no one (the system).
        for project in Project.objects.filter(pk__in=ids):
            record(
                tenant,
                Action.PROJECT_UPDATED,
                target=project,
                data={"changes": {"status": ["done", "archived"]}, "automatic": True},
            )
    return count


@shared_task
def purge_trashed_projects(days: int | None = None) -> dict[str, int]:
    """Periodic (Celery beat): delete projects that have been in the trash for ``days``.

    Each one is logged as ``project.deleted`` (by no one) in its tenant first.
    """
    from audit.log import Action, record

    days = settings.PROJECT_TRASH_DAYS if days is None else days
    cutoff = timezone.now() - timedelta(days=days)
    purged: dict[str, int] = {}
    for tenant in Tenant.objects.order_by("pk"):
        try:
            with tenant_context(tenant), transaction.atomic():
                # Locked (by pk, as everywhere): a restore committing meanwhile must
                # take it out of the trash before it goes, never after.
                old = list(
                    Project.objects.filter(deleted_at__lt=cutoff).order_by("pk").select_for_update()
                )
                for project in old:
                    record(
                        tenant,
                        Action.PROJECT_DELETED,
                        target=project,
                        data={"name": project.name, "status": project.status, "from_trash": True},
                    )
                    project.delete()
        except Exception:
            # One tenant's trouble mustn't keep every other tenant's trash past its date.
            logger.exception("Could not purge the trash of tenant %s", tenant.slug)
            continue
        if old:
            purged[tenant.slug] = len(old)
    logger.info("Purged trashed projects: %s", purged or "none")
    return purged


@shared_task
def send_mention_emails(comment_id: int, user_ids: list[int]) -> int:
    """Mail each member a comment mentions; returns how many mails went out.

    Checked here, when the mail goes: the comment and the membership must still
    exist, the address must be confirmed, and the person must not have turned
    these mails off. At most one per person and project every ten minutes.
    """
    from django.contrib.auth import get_user_model

    from accounts.emails import (
        app_link,
        first_in_cooldown,
        is_verified,
        one_line,
        send_template_mail,
        unsubscribe_context,
    )
    from accounts.models import wants_mail
    from tenancy.models import Membership

    from .models import Comment

    comment = Comment.all_tenants.select_related("project", "tenant").filter(pk=comment_id).first()
    if comment is None or comment.project.deleted_at is not None:
        return 0
    if not comment.tenant.is_active:  # Closed or suspended since it was queued.
        return 0
    from django.core.cache import cache

    from accounts.two_factor import is_enabled as two_factor_on

    from .mentions import mentioned_user_ids

    tenant = comment.tenant
    members = Membership.objects.filter(tenant=tenant, user_id__in=user_ids).values_list(
        "user_id", flat=True
    )
    # An edit since may have taken someone out.
    named = mentioned_user_ids(tenant, comment.body)
    users = list(get_user_model().objects.filter(pk__in=list(members), is_active=True))
    sent = 0
    for user in users:
        if user.pk == comment.author_id or user.pk not in named:
            continue
        if not is_verified(user) or not wants_mail(user, "mentions"):
            continue
        if tenant.require_two_factor and not two_factor_on(user):
            continue  # Locked out of the tenant: its comments aren't theirs to read.
        cooldown = f"mention_{comment.project_id}"
        if not first_in_cooldown(cooldown, user.pk, 600):
            continue
        context = {
            "user": user,
            "author": comment.author_username,
            "project": one_line(comment.project.name),
            "tenant": tenant.name,
            "body": comment.body if len(comment.body) <= 500 else comment.body[:500] + "…",
            "link": app_link("/projects", tenant=tenant.slug, comments=comment.project_id),
        }
        context["unsubscribe"], headers = unsubscribe_context(user, "mentions")
        try:
            send_template_mail(user.email, "mention", context, headers=headers)
        except Exception:
            # One bad address or a mail server hiccup mustn't cost the others theirs;
            # and the cooldown is given back, so the next mention can reach this one.
            logger.exception("Could not send a mention mail to user %s", user.pk)
            cache.delete(f"mail_cooldown_{cooldown}_{user.pk}")
            continue
        sent += 1
    return sent


@shared_task
def remind_due_projects() -> int:
    """Daily (Celery beat): tell each owner, in their Notifications, about an active
    project due today or tomorrow. Once per due date: moving the date reminds again.
    Returns how many reminders went out."""
    from notifications.models import Notification
    from notifications.services import notify
    from tenancy.models import Membership

    today = timezone.localdate()
    due = (
        Project.all_tenants.filter(
            tenant__is_active=True,
            status=Project.Status.ACTIVE,
            deleted_at__isnull=True,
            due_on__gte=today,
            due_on__lte=today + timedelta(days=1),
            owner__is_active=True,
        )
        .exclude(reminded_for=F("due_on"))
        .select_related("tenant", "owner")
        .order_by("pk")
    )
    from accounts.emails import queue

    sent = 0
    mail: dict[int, list[int]] = {}  # One mail per owner, listing everything due.
    try:
        for project in due:
            try:
                with transaction.atomic():
                    # Only an owner still in the tenant; mark it either way, to not
                    # look again.
                    member = Membership.objects.filter(
                        tenant=project.tenant, user=project.owner
                    ).exists()
                    if member:
                        sent += notify(
                            [project.owner],
                            Notification.Kind.PROJECT_DUE,
                            tenant=project.tenant,
                            project=project,
                            data={"due_on": project.due_on.isoformat()},
                        )
                    # Only if still this owner's and date: a hand-on meanwhile cleared
                    # the mark for the new owner, who must still be reminded.
                    Project.all_tenants.filter(
                        pk=project.pk, owner_id=project.owner_id, due_on=project.due_on
                    ).update(reminded_for=project.due_on)
            except Exception:
                # One bad project mustn't hold up everyone else's reminders; it is
                # not marked, so the next run tries it again.
                logger.exception("Could not remind about project %s", project.pk)
                continue
            if member:
                mail.setdefault(project.owner_id, []).append(project.pk)
    finally:
        # Whatever happened above, mail what was marked: it won't be looked at again.
        for user_id, project_ids in mail.items():
            queue(send_due_reminder_email, user_id, project_ids)
    return sent


@shared_task(bind=True, max_retries=3, default_retry_delay=600)
def send_due_reminder_email(self, user_id: int, project_ids: list[int]) -> int:
    """Mail an owner the projects of theirs due today or tomorrow, if they want it.
    Checked again here: still theirs, still active, still due. Returns 1 if sent."""
    from django.contrib.auth import get_user_model

    from accounts.emails import (
        app_link,
        is_verified,
        one_line,
        send_template_mail,
        unsubscribe_context,
    )
    from accounts.models import wants_mail

    user = get_user_model().objects.filter(pk=user_id, is_active=True).first()
    if user is None or not is_verified(user) or not wants_mail(user, "due_reminders"):
        return 0
    today = timezone.localdate()
    projects = list(
        Project.all_tenants.filter(
            pk__in=project_ids,
            owner=user,
            tenant__is_active=True,
            tenant__memberships__user=user,
            status=Project.Status.ACTIVE,
            deleted_at__isnull=True,
            due_on__gte=today,
            due_on__lte=today + timedelta(days=1),
        )
        .select_related("tenant")
        .order_by("due_on", "name")
    )
    from accounts.two_factor import is_enabled

    if not is_enabled(user):  # Not tenants that ask for two-factor they lack.
        projects = [p for p in projects if not p.tenant.require_two_factor]
    if not projects:
        return 0
    lines = [
        {
            "name": one_line(p.name),
            "tenant": p.tenant.name,
            "when": "today" if p.due_on == today else "tomorrow",
            "link": app_link("/projects", tenant=p.tenant.slug, due="soon"),
        }
        for p in projects
    ]
    context = {"user": user, "projects": lines}
    context["unsubscribe"], headers = unsubscribe_context(user, "due_reminders")
    try:
        send_template_mail(user.email, "due_reminder", context, headers=headers)
    except Exception as exc:
        # The projects are already marked: retry, or the owner never hears.
        logger.exception("Could not mail due reminders to user %s", user_id)
        raise self.retry(exc=exc) from exc
    return 1
