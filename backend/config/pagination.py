from rest_framework.pagination import CursorPagination


class NewestFirstCursorPagination(CursorPagination):
    """Newest first, in pages that follow a cursor, not a page number. For lists
    that grow while someone reads them (the audit log, webhook deliveries).

    With page numbers, each new row shifts every later page by one, so "next
    page" repeats or skips rows. A cursor names a place in the list instead, and
    no page counts the whole table. ``next`` and ``previous`` are links to
    follow; there is no ``count``. Needs ``created_at`` and ``id`` on the model.
    """

    ordering = ("-created_at", "-id")
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 200
