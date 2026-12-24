"""Project names are unique among a tenant's live projects in any case, by the
database's ``LOWER()`` (the ``unique_live_project_name_per_tenant`` constraint).

Clash checks fold names the same way, in the database. Python's ``str.lower()``
and ``iexact`` (``UPPER()`` on PostgreSQL) disagree with it on some letters: a
word-final capital sigma lowers to final sigma in Python but to plain sigma in
PostgreSQL, and the Kelvin sign (U+212A) lowers to "k" though it upper-cases to
itself. A check that folds differently
lets a clash through to the constraint, which answers with a server error.
"""

from collections.abc import Iterable

from django.db import connection
from django.db.models import QuerySet, Value
from django.db.models.functions import Lower

_CHUNK = 500  # Well under every backend's limit on query parameters.


def live_named(projects: QuerySet, name: str) -> QuerySet:
    """The live projects in ``projects`` whose name clashes with ``name``."""
    return projects.alias(folded_name=Lower("name")).filter(
        folded_name=Lower(Value(name)), deleted_at__isnull=True
    )


def fold(names: Iterable[str]) -> dict[str, str]:
    """Each name, folded as the unique constraint folds it."""
    names = list(dict.fromkeys(names))
    folded: dict[str, str] = {}
    with connection.cursor() as cursor:
        for start in range(0, len(names), _CHUNK):
            chunk = names[start : start + _CHUNK]
            cursor.execute("SELECT " + ", ".join(["LOWER(%s)"] * len(chunk)), chunk)
            folded.update(zip(chunk, cursor.fetchone(), strict=True))
    return folded
