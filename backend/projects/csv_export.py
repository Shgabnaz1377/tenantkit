"""Projects as CSV, in the importer's columns, so a file can go back in.

Cells that a spreadsheet would read as a formula get a leading apostrophe
(as the activity log export does); the importer takes it off again.
"""

import csv

from django.http import StreamingHttpResponse

from audit.csv_export import FORMULA_STARTS, safe
from tenancy.context import tenant_context

COLUMNS = ["name", "description", "status", "due_on", "owner"]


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
                    safe(project.owner.get_username() if project.owner else ""),
                ]
            )


def unsafe(value: str) -> str:
    """Undo ``safe``: drop the apostrophe it put before a formula character."""
    if value.startswith("'") and value[1:].startswith(FORMULA_STARTS):
        return value[1:]
    return value


def response(projects, tenant, filename: str) -> StreamingHttpResponse:
    streamed = StreamingHttpResponse(rows(projects, tenant), content_type="text/csv; charset=utf-8")
    streamed["Content-Disposition"] = f'attachment; filename="{filename}"'
    streamed["Cache-Control"] = "no-store"
    return streamed
