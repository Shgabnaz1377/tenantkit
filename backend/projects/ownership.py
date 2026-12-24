"""Handing projects to another member: one at a time or many at once."""

from __future__ import annotations

from rest_framework.exceptions import ValidationError

from audit.log import Action, record
from tenancy.models import Membership


def new_owner(tenant, username: str):
    """The active member of ``tenant`` called ``username``; a 400 otherwise."""
    membership = (
        Membership.objects.filter(
            tenant=tenant, user__username__iexact=username.strip(), user__is_active=True
        )
        .select_related("user")
        .first()
    )
    if membership is None:
        raise ValidationError({"user": "Choose an active member of this tenant."})
    return membership.user


def hand_on(project, user, *, tenant, actor, bulk: bool = False) -> bool:
    """Give ``project`` to ``user``: logged, and they are told. False if already theirs."""
    from notifications.models import Notification
    from notifications.services import notify

    if user.pk == project.owner_id:
        return False
    before = project.owner.get_username() if project.owner else None
    project.owner = user
    project.reminded_for = None  # The new owner hears about the date too.
    project.save(update_fields=["owner", "reminded_for", "updated_at"])
    data = {"from": before, "to": user.get_username()}
    if bulk:
        data["bulk"] = True
    record(tenant, Action.PROJECT_OWNER_CHANGED, actor=actor, target=project, data=data)
    notify(
        [user],
        Notification.Kind.PROJECT_ASSIGNED,
        tenant=tenant,
        actor=actor,
        project=project,
        data={"from": before},
    )
    return True
