"""@mentions in comments: who they name, and telling them."""

from __future__ import annotations

import re

from django.contrib.auth import get_user_model
from django.db.models.functions import Lower

from tenancy.models import Membership

from .names import fold

# Django usernames are letters, digits and @.+-_. An @ inside a name (alice@acme)
# would read as an email address, so a mention stops there; a trailing dot or dash
# is punctuation ("thanks @dave."), unless someone is called that ("@dave." with a
# member named "dave.").
MENTION = re.compile(r"(?<![\w.+@-])@([\w.+-]+)")
MAX_MENTIONS = 20


def names_in(body: str, known: set[str] | None = None) -> set[str]:
    """The (lowercase) names ``body`` mentions. A trailing dot or dash is read as
    punctuation, unless ``known`` (lowercase usernames) has the name with it."""
    names = set()
    for match in MENTION.finditer(body):
        raw = match.group(1).lower()
        names.add(raw if known is not None and raw in known else raw.rstrip(".-"))
    names.discard("")
    return names


def mentioned_names(tenant, body: str) -> set[str]:
    """The usernames ``body`` mentions, folded as the database folds them (see
    ``projects.names``: Python's lower() differs on some letters, and the
    members are matched in the database). A trailing dot or dash is punctuation
    unless a member of ``tenant`` has the name with it."""
    raws = [match.group(1) for match in MENTION.finditer(body)]
    variants = {v for raw in raws for v in (raw, raw.rstrip(".-")) if v}
    if not variants:
        return set()
    folded = fold(variants)
    members = set(
        Membership.objects.filter(tenant=tenant)
        .annotate(name=Lower("user__username"))
        .filter(name__in=set(folded.values()))
        .values_list("name", flat=True)
    )
    names = set()
    for raw in raws:
        whole, bare = folded.get(raw), folded.get(raw.rstrip(".-"))
        names.add(whole if whole in members else bare)
    names.discard(None)
    return names


def mentioned_members(tenant, body: str, author) -> list:
    """Active members of ``tenant`` that ``body`` mentions, not counting the author.
    At most MAX_MENTIONS, so one comment can't mail the whole company."""
    names = mentioned_names(tenant, body)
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
