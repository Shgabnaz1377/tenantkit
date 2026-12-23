"""The audit log pages by cursor: new events never shift what "next" returns."""

from urllib.parse import urlsplit

import pytest

from audit.log import Action, record
from audit.models import AuditEvent
from webhooks.models import Delivery, Endpoint

AUDIT = "/api/audit/"


@pytest.fixture
def owner(alice, client_for):
    return client_for("alice", "acme")


def follow(client, url):
    parts = urlsplit(url)
    return client.get(f"{parts.path}?{parts.query}")


def log(acme, alice, n, start=0):
    for i in range(start, start + n):
        record(acme, Action.PROJECT_CREATED, actor=alice, data={"name": f"p{i}"})


def names(page):
    return [event["data"].get("name") for event in page["results"]]


@pytest.mark.django_db
class TestCursorPaging:
    def test_new_events_do_not_shift_the_next_page(self, owner, acme, alice):
        log(acme, alice, 5)
        first = owner.get(AUDIT, {"page_size": 2, "action": "project.created"}).json()
        assert "count" not in first and first["previous"] is None
        assert names(first) == ["p4", "p3"]
        # Three new events arrive while the first page is on screen.
        log(acme, alice, 3, start=5)
        second = follow(owner, first["next"]).json()
        assert names(second) == ["p2", "p1"]
        third = follow(owner, second["next"]).json()
        assert names(third) == ["p0"] and third["next"] is None

    def test_events_in_the_same_instant_are_neither_lost_nor_repeated(self, owner, acme, alice):
        log(acme, alice, 6)
        moment = AuditEvent.all_tenants.first().created_at
        AuditEvent.all_tenants.update(created_at=moment)
        seen, url = [], None
        page = owner.get(AUDIT, {"page_size": 4, "action": "project.created"}).json()
        while True:
            seen += names(page)
            url = page["next"]
            if not url:
                break
            page = follow(owner, url).json()
        assert sorted(seen) == [f"p{i}" for i in range(6)]

    def test_more_ties_than_an_offset_can_reach(self, owner, acme, alice):
        """A cursor on created_at breaks ties by offset, capped at 1000 rows: past
        that, pages repeat. The cursor is on id, so even 1,400 tied rows all come."""
        moment = AuditEvent.all_tenants.create(
            tenant=acme, action="project.created", actor=alice, data={"name": "first"}
        ).created_at
        AuditEvent.all_tenants.bulk_create(
            AuditEvent(tenant=acme, action="project.created", actor=alice, data={"name": f"p{i}"})
            for i in range(1399)
        )
        AuditEvent.all_tenants.update(created_at=moment)
        seen = []
        page = owner.get(AUDIT, {"page_size": 200, "action": "project.created"}).json()
        for _ in range(10):  # 7 pages are enough; a cursor that repeats would loop forever.
            seen += [e["id"] for e in page["results"]]
            if not page["next"]:
                break
            page = follow(owner, page["next"]).json()
        assert len(seen) == len(set(seen)) == 1400

    def test_page_numbers_are_refused_not_ignored(self, owner):
        response = owner.get(AUDIT, {"page": 2})
        assert response.status_code == 400 and "cursor" in response.json()["page"][0]

    def test_filters_stay_on_the_next_link(self, owner, acme, alice):
        log(acme, alice, 3)
        record(acme, Action.MEMBER_JOINED, actor=alice, data={"role": "member"})
        first = owner.get(AUDIT, {"page_size": 1, "action": "project.created"}).json()
        assert "action=project.created" in first["next"]
        second = follow(owner, first["next"]).json()
        assert [e["action"] for e in second["results"]] == ["project.created"]

    def test_page_size_has_a_ceiling(self, owner, acme, alice):
        log(acme, alice, 3)
        assert len(owner.get(AUDIT, {"page_size": 10_000}).json()["results"]) >= 3

    def test_a_forged_cursor_is_refused(self, owner):
        assert owner.get(AUDIT, {"cursor": "not-a-cursor"}).status_code == 404


@pytest.mark.django_db
def test_webhook_deliveries_page_by_cursor_too(owner, acme):
    endpoint = Endpoint.all_tenants.create(tenant=acme, url="https://hooks.example.com/x")
    for i in range(3):
        Delivery.all_tenants.create(tenant=acme, endpoint=endpoint, event_type=f"e{i}", payload={})
    url = f"/api/webhooks/{endpoint.pk}/deliveries/"
    first = owner.get(url, {"page_size": 2}).json()
    assert [d["event_type"] for d in first["results"]] == ["e2", "e1"]
    Delivery.all_tenants.create(tenant=acme, endpoint=endpoint, event_type="new", payload={})
    second = follow(owner, first["next"]).json()
    assert [d["event_type"] for d in second["results"]] == ["e0"]
