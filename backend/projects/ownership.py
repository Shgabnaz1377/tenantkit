"""Handing projects to another member: one at a time or many at once."""

from __future__ import annotations

from rest_framework.exceptions import ValidationError

from audit.log import Action, record
from tenancy.models import Membership


def new_owner(tenant, username: str):
    """The active member of ``tenant`` called ``username``; a 400 otherwise."""
    from django.contrib.auth import get_user_model

    from accounts.emails import by_username

    members = Membership.objects.filter(tenant=tenant).values("user_id")
    # As sign-in finds a name: never a guess between look-alike older names.
    user = by_username(
        get_user_model().objects.filter(is_active=True, pk__in=members), username.strip()
    )
    if user is None:
        raise ValidationError({"user": "Choose an active member of this tenant."})
    return user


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
