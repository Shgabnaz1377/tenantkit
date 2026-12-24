"""The member list as CSV: owners and admins only, logged, formula-safe."""

import csv
import io

import pytest

from audit.models import AuditEvent
from projects.models import Project
from tenancy.context import tenant_context
from tenancy.models import Membership

from .conftest import _user

EXPORT = "/api/members/export/"


def rows(response):
    assert response.status_code == 200, response.content
    assert response["Content-Type"] == "text/csv; charset=utf-8"
    text = response.content.decode()
    assert text.startswith("\ufeff")
    return list(csv.DictReader(io.StringIO(text.removeprefix("\ufeff"))))


@pytest.mark.django_db
class TestMemberExport:
    def test_every_member_with_their_role_and_projects(self, alice, acme, client_for):
        dave = _user("dave", a=(acme, Membership.Role.ADMIN))
        gone = _user("=gone", a=(acme, Membership.Role.MEMBER))
        gone.is_active = False
        gone.save()
        with tenant_context(acme):
            Project.objects.create(name="Apollo", owner=dave)
            Project.objects.create(name="Zeus", owner=dave)
        response = client_for("alice", "acme").get(EXPORT)
        assert response["Content-Disposition"].startswith('attachment; filename="acme-members-')
        got = rows(response)
        assert [(r["username"], r["role"], r["active"], r["projects_owned"]) for r in got] == [
            ("alice", "owner", "yes", "0"),
            ("dave", "admin", "yes", "2"),
            ("'=gone", "member", "no", "0"),
        ]
        assert got[1]["email"] == "dave@example.com" and got[1]["two_factor"] == "no"
        assert len(got[0]["joined_on"]) == 10
        event = AuditEvent.all_tenants.get(tenant=acme, action="member.exported")
        assert event.actor == alice

    def test_admins_may_members_may_not(self, alice, acme, client_for):
        _user("dave", a=(acme, Membership.Role.ADMIN))
        _user("erin", a=(acme, Membership.Role.MEMBER))
        assert client_for("dave", "acme").get(EXPORT).status_code == 200
        assert client_for("erin", "acme").get(EXPORT).status_code == 403
        assert AuditEvent.all_tenants.filter(action="member.exported").count() == 1

    def test_only_this_tenant(self, alice, bob, acme, client_for):
        assert [r["username"] for r in rows(client_for("alice", "acme").get(EXPORT))] == ["alice"]


@pytest.mark.django_db
def test_downloads_share_the_export_rate(alice, acme, client_for, monkeypatch):
    from rest_framework.throttling import SimpleRateThrottle

    monkeypatch.setattr(
        SimpleRateThrottle,
        "THROTTLE_RATES",
        {**SimpleRateThrottle.THROTTLE_RATES, "export": "2/hour"},
    )
    session = client_for("alice", "acme")
    assert [session.get(EXPORT).status_code for _ in range(3)] == [200, 200, 429]
    assert session.get("/api/members/").status_code == 200  # The list isn't throttled.
