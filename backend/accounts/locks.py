"""Hold a name while checking that nobody else has it.

Emails, and usernames in any case, must be unique, but the database can't say
so for the stock user model (its username is unique only as typed, and email
not at all). Two sign-ups or confirmations at once could each find the name free
and both take it. A transaction-scoped advisory lock on the folded name makes
the second wait for the first, so its check sees the first one's row.

SQLite (development, tests) runs one writer at a time, so needs nothing.
"""

from django.db import connection


def hold(kind: str, value: str) -> None:
    """Lock ``value`` of ``kind`` (e.g. "email") until the current transaction ends."""
    if connection.vendor != "postgresql" or not value:
        return
    with connection.cursor() as cursor:
        # Folded by the database, the way ``__iexact`` compares (UPPER): Python's
        # lower() would tell apart names the check treats as one (a dotless i and i).
        cursor.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s || UPPER(%s), 0))",
            [f"tenantkit.{kind}:", value],
        )
