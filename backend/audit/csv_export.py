"""The audit log as CSV, streamed, and safe to open in a spreadsheet."""

import csv
import json

from django.http import StreamingHttpResponse

from tenancy.context import tenant_context

COLUMNS = [
    "time",
    "actor",
    "action",
    "description",
    "target_type",
    "target_id",
    "target",
    "data",
]
# A cell starting with one of these is a formula to Excel and friends, and
# audit fields carry text that users typed (project names, emails).
FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")


def safe(value) -> str:
    text = "" if value is None else str(value)
    return f"'{text}" if text.startswith(FORMULA_STARTS) else text


class _Echo:
    def write(self, value):
        return value


def rows(events, tenant):
    writer = csv.writer(_Echo())
    yield "\ufeff"  # Byte-order mark: Excel then reads the file as UTF-8.
    yield writer.writerow(COLUMNS)
    # Streaming runs after the view has returned and left the tenant, so enter
    # it again: row-level security then still applies to these queries.
    with tenant_context(tenant):
        yield from _event_rows(writer, events)


def _event_rows(writer, events):
    for event in events.iterator(chunk_size=1000):
        yield writer.writerow(
            [
                safe(value)
                for value in (
                    event.created_at.isoformat(),
                    event.actor_username,
                    event.action,
                    event.get_action_display(),
                    event.target_type,
                    event.target_id,
                    event.target_repr,
                    json.dumps(event.data, ensure_ascii=False, sort_keys=True)
                    if event.data
                    else "",
                )
            ]
        )


def response(events, tenant, filename: str) -> StreamingHttpResponse:
    streamed = StreamingHttpResponse(rows(events, tenant), content_type="text/csv; charset=utf-8")
    streamed["Content-Disposition"] = f'attachment; filename="{filename}"'
    streamed["Cache-Control"] = "no-store"
    return streamed
