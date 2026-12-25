from rest_framework.exceptions import ValidationError
from rest_framework.pagination import CursorPagination


class NewestFirstCursorPagination(CursorPagination):
    """Newest first, in pages that follow a cursor, not a page number. For lists
    that grow while someone reads them (the audit log, webhook deliveries).

    With page numbers, each new row shifts every later page by one, so "next
    page" repeats or skips rows. A cursor names a place in the list instead, and
    no page counts the whole table. ``next`` and ``previous`` are links to
    follow; there is no ``count``.

    The cursor sits on ``id``: unique, so rows that share a timestamp (a bulk
    write) can't be skipped or repeated, and ids rise in insertion order.
    Models paged this way want an index on (the list's filter, ``-id``).
    """

    ordering = "-id"
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 200

    def paginate_queryset(self, queryset, request, view=None):
        # These lists paged by number before. An old client asking for ?page=N
        # would get the first page every time and loop: say so instead.
        if "page" in request.query_params:
            raise ValidationError(
                {"page": ["This list pages by cursor. Follow the next link instead of page=."]}
            )
        return super().paginate_queryset(queryset, request, view)


class RecentlyDeletedCursorPagination(NewestFirstCursorPagination):
    """The trash: most recently deleted first, by cursor, as others trash and purge."""

    ordering = ("-deleted_at", "-id")


class OldestFirstCursorPagination(NewestFirstCursorPagination):
    """The same, oldest first: for a conversation read from the top (comments)."""

    ordering = "id"
