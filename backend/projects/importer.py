"""Import projects from CSV: check every row, then make all of them or none.

The file needs a header row. ``name`` is required; ``description``, ``status``
(defaults to active), ``due_on`` (a date, YYYY-MM-DD) and ``owner`` (a member's
user name; defaults to whoever imports) are optional columns. The export writes
the same columns, so an exported file can be imported again. Other columns
are an error rather than silently dropped, so a typo in a header doesn't
lose a column. A UTF-8 byte-order mark (as spreadsheets write) is ignored.
"""

from __future__ import annotations

import csv
import io
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date

from django.conf import settings
from django.db.models.functions import Lower

from .csv_export import unsafe
from .models import Project
from .names import fold

ISO_DAY = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)

# The reader refuses fields over 128 KiB by default, and descriptions have no limit.
# Set once, here: the limit is process-wide, so raising it per call could race. The
# request size bounds a field anyway.
csv.field_size_limit(2**31 - 1)

COLUMNS = ("name", "description", "status", "due_on", "owner")
NAME_MAX = Project._meta.get_field("name").max_length


class FileError(Exception):
    """The file as a whole can't be read (no header, too many rows...)."""


@dataclass
class Row:
    line: int
    name: str
    description: str
    status: str
    due_on: str = ""
    owner: str = ""
    errors: list[str] = field(default_factory=list)

    @property
    def due_date(self) -> date | None:
        """``due_on`` as a date; None if empty (check() reports a bad one)."""
        # Only YYYY-MM-DD: fromisoformat also reads other ISO forms ("2027-W13-3",
        # a week date, is ten characters too) as some other day.
        if not self.due_on or not ISO_DAY.fullmatch(self.due_on):
            return None
        try:
            return date.fromisoformat(self.due_on)
        except ValueError:
            return None

    def as_dict(self) -> dict:
        return {
            "line": self.line,
            "name": self.name,
            "description": self.description,
            "status": self.status,
            "due_on": self.due_on,
            "owner": self.owner,
            "errors": self.errors,
        }


def parse(text: str) -> list[Row]:
    """Rows of ``text``, each with its own errors. Raises ``FileError``."""
    text = text.removeprefix("\ufeff")
    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        header = next(reader)
    except StopIteration:
        raise FileError("The file is empty. Its first line must name the columns.") from None
    except csv.Error as exc:
        raise FileError(f"This isn't a readable CSV file: {exc}.") from None
    columns = [column.strip().lower() for column in header]
    # A blank column name is a spreadsheet's trailing comma: ignored while it stays
    # empty. A value under it is an error below, so a cleared header loses nothing.
    unknown = [c for c in columns if c and c not in COLUMNS]
    if unknown:
        raise FileError(
            f"Unknown column(s): {', '.join(unknown)}. "
            "Use name, description, status, due_on and owner."
        )
    if "name" not in columns:
        raise FileError("The first line must name the columns, and one must be 'name'.")
    named = [c for c in columns if c]
    if len(set(named)) != len(named):
        raise FileError("A column is named twice.")

    limit = settings.PROJECT_IMPORT_MAX_ROWS
    rows: list[Row] = []
    try:
        # Where each row starts: line_num is where it ends, once read, and a quoted
        # description (as the export writes them) can span several lines.
        starts = reader.line_num + 1
        for values in reader:
            line, starts = starts, reader.line_num + 1
            if not any(value.strip() for value in values):
                continue  # Blank lines, often at the end.
            if len(rows) == limit:
                raise FileError(f"Import at most {limit} projects at a time.")
            cells = (unsafe(v.strip()) for v in values)
            record = dict(zip(columns, cells, strict=False))
            row = Row(
                line=line,
                name=record.get("name", ""),
                description=record.get("description", ""),
                status=(record.get("status") or Project.Status.ACTIVE).lower(),
                due_on=record.get("due_on", ""),
                owner=record.get("owner", ""),
            )
            if len(values) > len(columns):
                row.errors.append("This line has more values than there are columns.")
            elif any(
                not column and value.strip() for column, value in zip(columns, values, strict=False)
            ):
                row.errors.append("This line has a value in a column with no name.")
            rows.append(row)
    except csv.Error as exc:
        raise FileError(f"Line {reader.line_num} can't be read: {exc}.") from None
    if not rows:
        raise FileError("The file has a header but no projects.")
    return rows


def check(rows: list[Row], owners: dict | None = None) -> bool:
    """Add each row's errors, against the file and the live projects. True if none.

    ``owners`` maps the owner names written in ``rows`` to the tenant's active
    members they name; a row's ``owner`` must be one of them."""
    folded = fold(row.name for row in rows if row.name)
    names = Counter(folded[row.name] for row in rows if row.name)
    taken = set(
        Project.objects.annotate(lower_name=Lower("name"))
        .filter(deleted_at__isnull=True, lower_name__in=list(names))
        .values_list("lower_name", flat=True)
    )
    for row in rows:
        if not row.name:
            row.errors.append("A name is needed.")
        elif len(row.name) > NAME_MAX:
            row.errors.append(f"Names can be at most {NAME_MAX} characters.")
        elif folded[row.name] in taken:
            row.errors.append("A project with this name already exists.")
        elif names[folded[row.name]] > 1:
            row.errors.append("Another line in this file has the same name.")
        if row.status not in Project.Status.values:
            row.errors.append(f"Status must be one of: {', '.join(Project.Status.values)}.")
        if row.due_on and row.due_date is None:
            row.errors.append("A due date must look like 2027-03-31 (year-month-day).")
        if row.owner and row.owner not in (owners or {}):
            row.errors.append("The owner must be an active member of this tenant.")
    return not any(row.errors for row in rows)
