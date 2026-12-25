"""Fixes from the 75th bug-hunt pass (backend)."""

import pytest

from projects import importer
from tenancy.context import tenant_context


@pytest.mark.django_db
def test_a_week_date_is_not_a_due_date(acme):
    rows = importer.parse("name,due_on\nApollo,2027-W13-3\nGemini,2027-03-31\n")
    with tenant_context(acme):
        importer.check(rows)
    assert rows[0].errors and rows[0].due_date is None
    assert not rows[1].errors


def test_errors_name_the_line_a_multi_line_row_starts_on():
    text = 'name,description,status\nApollo,"one\ntwo\nthree",nope\n\nGemini,,nope\n'
    rows = importer.parse(text)
    assert [row.line for row in rows] == [2, 6]
