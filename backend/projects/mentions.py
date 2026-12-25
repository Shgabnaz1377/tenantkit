"""@mentions in comments: who they name, and telling them."""

from __future__ import annotations

import re
from collections import defaultdict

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


def mentioned_user_ids(tenant, body: str) -> set[int]:
    """The active members of ``tenant`` that ``body`` mentions.

    Names are folded as the database folds them (see ``projects.names``: Python's
    lower() differs on some letters). A trailing dot or dash is punctuation unless
    a member has the name with it. Where older accounts differ only in case
    ("Alice" and "alice"), only the exact name typed counts, never both: the same
    rule as sign-in (``accounts.emails.by_username``)."""
    raws = [match.group(1) for match in MENTION.finditer(body)]
    variants = {v for raw in raws for v in (raw, raw.rstrip(".-")) if v}
    if not variants:
        return set()
    folded = fold(variants)
    named = defaultdict(list)
    for user_id, username, name in (
        # Active accounts only, as sign-in: a deactivated look-alike mustn't hide
        # the active one.
        Membership.objects.filter(tenant=tenant, user__is_active=True)
        .annotate(name=Lower("user__username"))
        .filter(name__in=set(folded.values()))
        .values_list("user_id", "user__username", "name")
    ):
        named[name].append((user_id, username))
    ids = set()
    for raw in raws:
        typed = raw if folded.get(raw) in named else raw.rstrip(".-")
        found = named.get(folded.get(typed), [])
        if len(found) == 1:
            ids.add(found[0][0])
        else:
            ids.update(user_id for user_id, username in found if username == typed)
    return ids


def mentioned_members(tenant, body: str, author) -> list:
    """Active members of ``tenant`` that ``body`` mentions, not counting the author.
    At most MAX_MENTIONS, so one comment can't mail the whole company."""
    ids = mentioned_user_ids(tenant, body)
    if not ids:
        return []
    return list(
        get_user_model()
        .objects.filter(pk__in=ids, is_active=True)
        .exclude(pk=author.pk)
        .order_by("pk")[:MAX_MENTIONS]
    )
