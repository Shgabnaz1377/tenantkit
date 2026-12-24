"""Handing a project to another member."""

import pytest

from audit.models import AuditEvent
from projects.models import Project
from projects.tasks import remind_due_projects
from tenancy.models import Membership

from .conftest import _user
from .test_due_dates import day

PROJECTS = "/api/projects/"
INBOX = "/api/me/notifications/"


@pytest.fixture
def dave(acme):
    return _user("dave", a=(acme, Membership.Role.MEMBER))


@pytest.fixture
def erin(acme):
    return _user("erin", a=(acme, Membership.Role.MEMBER))


@pytest.fixture
def owner(alice, client_for):
    return client_for("alice", "acme")


def make(session, name="Apollo", **extra):
    return session.post(PROJECTS, {"name": name, **extra}, format="json").json()


def hand(session, project, user, **kwargs):
    return session.post(
        f"{PROJECTS}{project['id']}/owner/", {"user": user}, format="json", **kwargs
    )


@pytest.mark.django_db
class TestChangeOwner:
    def test_the_owner_hands_it_on_and_it_is_logged(self, owner, alice, dave):
        project = make(owner)
        response = hand(owner, project, "Dave")
        assert response.status_code == 200
        assert response.json()["owner"] == "dave"
        assert response.json()["version"] == project["version"] + 1
        assert response["ETag"] == f'"{project["version"] + 1}"'
        event = AuditEvent.all_tenants.get(action="project.owner_changed")
        assert event.data == {"from": "alice", "to": "dave"}
        assert event.actor_username == "alice"

    def test_the_new_owner_is_told(self, owner, dave, client_for):
        project = make(owner)
        hand(owner, project, "dave")
        (item,) = client_for("dave", "acme").get(INBOX).json()["results"]
        assert item["kind"] == "project_assigned"
        assert item["actor"] == "alice"
        assert item["data"]["from"] == "alice"
        assert item["data"]["project_name"] == "Apollo"
        # Still shown once it's done; hidden while in the trash.
        owner.patch(f"{PROJECTS}{project['id']}/", {"status": "done"}, format="json")
        assert len(client_for("dave", "acme").get(INBOX).json()["results"]) == 1
        owner.delete(f"{PROJECTS}{project['id']}/")
        assert client_for("dave", "acme").get(INBOX).json()["results"] == []

    def test_a_member_who_doesnt_own_it_cannot(self, owner, dave, erin, client_for):
        project = make(owner)
        response = hand(client_for("dave", "acme"), project, "dave")
        assert response.status_code == 403
        assert Project.all_tenants.get().owner.username == "alice"

    def test_the_new_owner_may_hand_it_on_again(self, owner, dave, erin, client_for):
        project = make(owner)
        hand(owner, project, "dave")
        assert hand(client_for("dave", "acme"), project, "erin").json()["owner"] == "erin"

    def test_an_admin_may_hand_on_anyones(self, owner, dave, erin, client_for, acme):
        project = make(client_for("dave", "acme"), "Daves")
        assert hand(owner, project, "erin").json()["owner"] == "erin"

    @pytest.mark.parametrize("who", ["bob", "nobody", "", "frank"])
    def test_only_to_an_active_member(self, owner, bob, dave, who, acme):
        if who == "frank":
            _user("frank", a=(acme, Membership.Role.MEMBER)).__class__.objects.filter(
                username="frank"
            ).update(is_active=False)
        project = make(owner)
        response = hand(owner, project, who)
        assert response.status_code == 400
        assert "user" in response.json()
        assert not AuditEvent.all_tenants.filter(action="project.owner_changed").exists()

    def test_to_the_same_owner_changes_nothing(self, owner):
        project = make(owner)
        response = hand(owner, project, "alice")
        assert response.status_code == 200
        assert response.json()["version"] == project["version"]
        assert not AuditEvent.all_tenants.filter(action="project.owner_changed").exists()

    def test_a_stale_if_match_is_412(self, owner, dave):
        project = make(owner)
        owner.patch(f"{PROJECTS}{project['id']}/", {"name": "Apollo 2"}, format="json")
        response = hand(owner, project, "dave", HTTP_IF_MATCH=f'"{project["version"]}"')
        assert response.status_code == 412
        assert Project.all_tenants.get().owner.username == "alice"

    def test_due_reminders_follow_the_new_owner(self, owner, dave, client_for):
        project = make(owner, due_on=day(1))
        assert remind_due_projects() == 1
        hand(owner, project, "dave")
        assert remind_due_projects() == 1
        kinds = [i["kind"] for i in client_for("dave", "acme").get(INBOX).json()["results"]]
        assert sorted(kinds) == ["project_assigned", "project_due"]
        # Alice's reminder hides: it isn't hers to worry about any more.
        assert owner.get(INBOX).json()["results"] == []

    def test_api_keys_with_write_access_may(self, owner, dave):
        # Same rules as the other writes: a key acts as the member who made it.
        project = make(owner)
        key = owner.post(
            "/api/api-keys/", {"name": "ci", "read_only": False}, format="json"
        ).json()["key"]
        from rest_framework.test import APIClient

        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Api-Key {key}")
        response = client.post(f"{PROJECTS}{project['id']}/owner/", {"user": "dave"}, format="json")
        assert response.status_code == 200
