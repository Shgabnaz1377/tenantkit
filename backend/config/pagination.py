import binascii
from base64 import urlsafe_b64decode, urlsafe_b64encode
from datetime import datetime

from django.db.models import Q
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.pagination import CursorPagination
from rest_framework.utils.urls import replace_query_param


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
    """The trash: most recently deleted first, by a cursor on (deleted_at, id).

    DRF's cursor holds the first ordering field only and pages ties by an offset,
    but one bulk trash gives many projects the same ``deleted_at``: restoring one
    of them between pages would skip another. This cursor names the last row by
    both fields, so ties page by id and nothing is skipped or repeated.
    """

    def paginate_queryset(self, queryset, request, view=None):
        if "page" in request.query_params:
            return super().paginate_queryset(queryset, request, view)  # Its 400.
        self.request = request
        self.page_size = self.get_page_size(request)
        queryset = queryset.order_by("-deleted_at", "-id")
        after = self._decode(request.query_params.get(self.cursor_query_param))
        if after is not None:
            when, pk = after
            queryset = queryset.filter(Q(deleted_at__lt=when) | Q(deleted_at=when, id__lt=pk))
        rows = list(queryset[: self.page_size + 1])
        self.has_next = len(rows) > self.page_size
        self.page = rows[: self.page_size]
        return self.page

    def _decode(self, cursor):
        if not cursor:
            return None
        try:
            when, pk = urlsafe_b64decode(cursor.encode()).decode().split("|")
            when, pk = datetime.fromisoformat(when), int(pk)
            if not 0 < pk < 2**63:
                raise ValueError(pk)  # Past what the database can compare.
            return when, pk
        except (ValueError, UnicodeDecodeError, binascii.Error):
            raise NotFound("Invalid cursor.") from None

    def get_next_link(self):
        if not self.has_next:
            return None
        last = self.page[-1]
        cursor = urlsafe_b64encode(f"{last.deleted_at.isoformat()}|{last.pk}".encode()).decode()
        return replace_query_param(
            self.request.build_absolute_uri(), self.cursor_query_param, cursor
        )

    def get_previous_link(self):
        return None  # The panel only ever shows more.


class OldestFirstCursorPagination(NewestFirstCursorPagination):
    """The same, oldest first: for a conversation read from the top (comments)."""

    ordering = "id"
