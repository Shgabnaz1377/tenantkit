"""@mentions in comments: who they name, and telling them."""

from __future__ import annotations

import re

from django.contrib.auth import get_user_model
from django.db.models.functions import Lower

from tenancy.models import Membership

# Django usernames are letters, digits and @.+-_. An @ inside a name (alice@acme)
# would read as an email address, so a mention stops there; a trailing dot or dash
# is punctuation ("thanks @dave.").
MENTION = re.compile(r"(?<![\w.+@-])@([\w.+-]+)")
MAX_MENTIONS = 20


def names_in(body: str) -> set[str]:
    names = {match.group(1).rstrip(".-").lower() for match in MENTION.finditer(body)}
    names.discard("")
    return names


def mentioned_members(tenant, body: str, author) -> list:
    """Active members of ``tenant`` that ``body`` mentions, not counting the author.
    At most MAX_MENTIONS, so one comment can't mail the whole company."""
    names = names_in(body)
    if not names:
        return []
    user_ids = (
        Membership.objects.filter(tenant=tenant, user__is_active=True)
        .annotate(name=Lower("user__username"))
        .filter(name__in=names)
        .exclude(user=author)
        .values_list("user_id", flat=True)
    )
    return list(
        get_user_model().objects.filter(pk__in=list(user_ids)).order_by("pk")[:MAX_MENTIONS]
    )
