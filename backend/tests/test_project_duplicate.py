"""Duplicating a project: a fresh, active copy owned by whoever asked."""

from datetime import date

import pytest

from audit.models import AuditEvent
from projects.models import Project
from tenancy.context import tenant_context
from tenancy.models import Membership

from .conftest import _user


@pytest.fixture
def dave(acme):
    return _user("dave", a=(acme, Membership.Role.MEMBER))


@pytest.fixture
def apollo(acme, alice):
    with tenant_context(acme):
        return Project.objects.create(
            name="Apollo",
            description="To the moon",
            status="done",
            due_on=date(2027, 3, 31),
            owner=alice,
        )


def copy(session, project, **body):
    return session.post(f"/api/projects/{project.pk}/duplicate/", body, format="json")


@pytest.mark.django_db
class TestDuplicate:
    def test_a_member_gets_an_active_copy_of_their_own(self, apollo, dave, acme, client_for):
        response = copy(client_for("dave", "acme"), apollo)
        assert response.status_code == 201, response.content
        body = response.json()
        assert response["ETag"] == f'"{body["version"]}"'
        assert (body["name"], body["owner"], body["status"]) == ("Apollo (copy)", "dave", "active")
        assert (body["description"], body["due_on"]) == ("To the moon", "2027-03-31")
        event = AuditEvent.all_tenants.get(tenant=acme, action="project.created")
        assert event.target_id == str(body["id"]) and event.actor == dave
        assert event.data == {"copied_from": "Apollo", "copied_from_id": apollo.pk}
        apollo.refresh_from_db()
        assert apollo.status == "done" and apollo.owner.username == "alice"

    def test_the_next_free_copy_name(self, apollo, client_for):
        session = client_for("alice", "acme")
        names = [copy(session, apollo).json()["name"] for _ in range(3)]
        assert names == ["Apollo (copy)", "Apollo (copy 2)", "Apollo (copy 3)"]

    def test_a_trashed_copy_frees_its_name(self, apollo, client_for):
        session = client_for("alice", "acme")
        first = copy(session, apollo).json()
        session.delete(f"/api/projects/{first['id']}/")
        assert copy(session, apollo).json()["name"] == "Apollo (copy)"

    def test_a_long_name_is_cut_to_fit(self, acme, alice, client_for):
        with tenant_context(acme):
            long = Project.objects.create(name="x" * 200, owner=alice)
        name = copy(client_for("alice", "acme"), long).json()["name"]
        assert len(name) == 200 and name.endswith("x (copy)")

    def test_a_name_of_your_own(self, apollo, client_for):
        session = client_for("alice", "acme")
        assert copy(session, apollo, name="  Artemis ").json()["name"] == "Artemis"
        response = copy(session, apollo, name="apollo")
        assert response.status_code == 409 and response.json()["code"] == "name_taken"
        assert copy(session, apollo, name=" ").status_code == 400

    def test_not_from_the_trash_or_another_tenant(self, apollo, client_for, bob):
        session = client_for("alice", "acme")
        session.delete(f"/api/projects/{apollo.pk}/")
        assert copy(session, apollo).status_code == 404
        assert copy(client_for("bob", "globex"), apollo).status_code == 404

    def test_the_plan_limit_applies(self, apollo, acme, client_for, settings):
        settings.PLANS = {"one": {"label": "One", "limits": {"projects": 1}}}
        acme.plan = "one"
        acme.save()
        response = copy(client_for("alice", "acme"), apollo)
        assert response.status_code == 403 and response.json()["code"] == "plan_limit"

    def test_a_retry_is_not_done_twice(self, apollo, client_for):
        session = client_for("alice", "acme")
        headers = {"HTTP_IDEMPOTENCY_KEY": "copy-1"}
        first = session.post(f"/api/projects/{apollo.pk}/duplicate/", {}, format="json", **headers)
        again = session.post(f"/api/projects/{apollo.pk}/duplicate/", {}, format="json", **headers)
        assert first.json()["id"] == again.json()["id"]
        assert again["Idempotent-Replayed"] == "true"
