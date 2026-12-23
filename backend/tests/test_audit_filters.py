"""Audit log filters and the CSV download."""

import csv
import io
from datetime import timedelta

import pytest
from django.utils import timezone

from audit.csv_export import safe
from audit.log import Action, record
from audit.models import AuditEvent
from tenancy.models import Membership

URL = "/api/audit/"


def csv_rows(response):
    text = b"".join(response.streaming_content).decode("utf-8")
    assert text.startswith("\ufeff")
    return list(csv.DictReader(io.StringIO(text[1:])))


@pytest.fixture
def owner(alice, client_for):
    return client_for("alice", "acme")


@pytest.fixture
def history(acme, alice, bob):
    """Three events: two by alice (now, 3 days ago), one by bob (10 days ago)."""
    now = timezone.now()
    made = [
        (alice, Action.PROJECT_CREATED, now),
        (alice, Action.THEME_UPDATED, now - timedelta(days=3)),
        (bob, Action.PROJECT_DELETED, now - timedelta(days=10)),
    ]
    for actor, action, when in made:
        event = record(acme, action, actor=actor, data={"name": "x"})
        AuditEvent.all_tenants.filter(pk=event.pk).update(created_at=when)
    return now


@pytest.mark.django_db
class TestFilters:
    def test_by_actor_any_case(self, owner, history):
        data = owner.get(f"{URL}?actor=ALICE").json()
        assert {e["action"] for e in data["results"]} == {"project.created", "theme.updated"}

    def test_by_time(self, owner, history):
        since = (history - timedelta(days=5)).isoformat()
        before = (history - timedelta(days=1)).isoformat()
        params = {"since": since, "before": before}
        data = owner.get(URL, params).json()
        assert [e["action"] for e in data["results"]] == ["theme.updated"]

    def test_combined_and_empty_values_ignored(self, owner, history):
        data = owner.get(URL, {"actor": "alice", "action": "project.created", "since": ""}).json()
        assert [e["action"] for e in data["results"]] == ["project.created"]

    @pytest.mark.parametrize(
        ("params", "field"),
        [
            ({"action": "nope"}, "action"),
            ({"since": "yesterday"}, "since"),
            ({"since": "2026-01-02T00:00Z", "before": "2026-01-01T00:00Z"}, "before"),
        ],
    )
    def test_bad_values(self, owner, params, field):
        response = owner.get(URL, params)
        assert response.status_code == 400 and field in response.json()

    def test_actions_menu(self, owner):
        values = [a["value"] for a in owner.get(f"{URL}actions/").json()]
        assert values == AuditEvent.Action.values


@pytest.mark.django_db
class TestCsv:
    def test_download(self, owner, acme, history):
        response = owner.get(f"{URL}export/", {"actor": "alice"})
        assert response.status_code == 200
        assert response["Content-Type"] == "text/csv; charset=utf-8"
        assert 'filename="acme-activity-' in response["Content-Disposition"]
        rows = csv_rows(response)
        assert [r["action"] for r in rows] == ["project.created", "theme.updated"]
        assert rows[0]["actor"] == "alice"
        assert rows[0]["description"] == "Project created"
        assert rows[0]["data"] == '{"name": "x"}'
        event = AuditEvent.all_tenants.get(tenant=acme, action="audit.exported")
        assert event.data == {"actor": "alice"}

    def test_formulas_are_defused(self, owner, acme, alice):
        owner.post("/api/projects/", {"name": "=HYPERLINK(1)"}, format="json")
        rows = csv_rows(owner.get(f"{URL}export/"))
        assert rows[-1]["target"] == "'=HYPERLINK(1)"

    def test_row_cap(self, owner, history, settings):
        settings.AUDIT_EXPORT_MAX_ROWS = 2
        assert len(csv_rows(owner.get(f"{URL}export/"))) == 2

    def test_only_this_tenant_and_only_admins(self, alice, bob, acme, globex, client_for, history):
        assert csv_rows(client_for("bob", "globex").get(f"{URL}export/")) == []
        Membership.objects.filter(user=bob, tenant=globex).update(role="member")
        assert client_for("bob", "globex").get(f"{URL}export/").status_code == 403

    def test_throttled_like_other_exports(self, owner, monkeypatch):
        from rest_framework.throttling import SimpleRateThrottle

        monkeypatch.setattr(
            SimpleRateThrottle,
            "THROTTLE_RATES",
            {**SimpleRateThrottle.THROTTLE_RATES, "export": "1/hour"},
        )
        assert owner.get(f"{URL}export/").status_code == 200
        assert owner.get(f"{URL}export/").status_code == 429
        assert owner.get(URL).status_code == 200  # The list isn't throttled.


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("=1+1", "'=1+1"),
        ("+1", "'+1"),
        ("-1", "'-1"),
        ("@SUM(A1)", "'@SUM(A1)"),
        ("\tx", "'\tx"),
        ("plain", "plain"),
        (None, ""),
        (3, "3"),
    ],
)
def test_safe(value, expected):
    assert safe(value) == expected
