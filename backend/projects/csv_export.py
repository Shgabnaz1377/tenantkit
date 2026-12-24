"""Projects as CSV, in the importer's columns, so a file can go back in.

Cells that a spreadsheet would read as a formula get a leading apostrophe
(as the activity log export does); the importer takes it off again. Text that
already starts with apostrophes before a formula character gets one more, so
taking one off always gives back what was stored.
"""

import csv
import re

from django.http import StreamingHttpResponse

from audit.csv_export import FORMULA_STARTS
from tenancy.context import tenant_context

COLUMNS = ["name", "description", "status", "due_on", "owner"]
# Any apostrophes, then a character that starts a formula.
_ESCAPED = re.compile("'*[" + re.escape("".join(FORMULA_STARTS)) + "]")


def safe(value: str) -> str:
    """``value`` as a cell no spreadsheet runs; ``unsafe`` reverses it exactly."""
    return f"'{value}" if _ESCAPED.match(value) else value


def unsafe(value: str) -> str:
    """Undo ``safe``: one apostrophe off text that is apostrophes then a formula
    character. Other text, "'Tis the season" say, is left as it is."""
    return value[1:] if value.startswith("'") and _ESCAPED.match(value) else value


class _Echo:
    def write(self, value):
        return value


def rows(projects, tenant):
    writer = csv.writer(_Echo())
    yield "\ufeff"  # Byte-order mark: Excel then reads the file as UTF-8.
    yield writer.writerow(COLUMNS)
    # Streaming runs after the view has returned; enter the tenant again so
    # the scoped manager and row-level security still apply.
    with tenant_context(tenant):
        for project in projects.iterator(chunk_size=500):
            yield writer.writerow(
                [
                    safe(project.name),
                    safe(project.description),
                    project.status,
                    project.due_on.isoformat() if project.due_on else "",
                    # Only someone the importer would take: an active member.
                    safe(project.owner.get_username() if project.owner_is_member else ""),
                ]
            )


def response(projects, tenant, filename: str) -> StreamingHttpResponse:
    streamed = StreamingHttpResponse(rows(projects, tenant), content_type="text/csv; charset=utf-8")
    streamed["Content-Disposition"] = f'attachment; filename="{filename}"'
    streamed["Cache-Control"] = "no-store"
    return streamed
