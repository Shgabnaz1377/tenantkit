"""Each project's history: what changed, by whom, readable by any member."""

import pytest

from tenancy.models import Membership

from .conftest import _user

PROJECTS = "/api/projects/"


@pytest.fixture
def owner(alice, client_for):
    return client_for("alice", "acme")


@pytest.fixture
def dave(acme):
    return _user("dave", a=(acme, Membership.Role.MEMBER))


def make(session, name="Apollo", **extra):
    return session.post(PROJECTS, {"name": name, **extra}, format="json").json()


def history(session, project):
    response = session.get(f"{PROJECTS}{project['id']}/history/")
    assert response.status_code == 200, response.content
    return response.json()["results"]


@pytest.mark.django_db
class TestProjectHistory:
    def test_each_edit_says_what_changed_from_and_to(self, owner):
        project = make(owner, description="First")
        url = f"{PROJECTS}{project['id']}/"
        owner.patch(url, {"name": "Apollo 2", "due_on": "2027-03-31"}, format="json")
        owner.patch(url, {"status": "done"}, format="json")
        events = history(owner, project)
        assert [e["action"] for e in events] == [
            "project.updated",
            "project.updated",
            "project.created",
        ]
        assert events[0]["data"] == {"changes": {"status": ["active", "done"]}}
        assert events[1]["data"] == {
            "changes": {"name": ["Apollo", "Apollo 2"], "due_on": [None, "2027-03-31"]}
        }
        assert events[0]["actor"] == "alice"

    def test_a_save_that_changes_nothing_logs_nothing(self, owner):
        project = make(owner)
        owner.patch(f"{PROJECTS}{project['id']}/", {"name": "Apollo"}, format="json")
        assert [e["action"] for e in history(owner, project)] == ["project.created"]

    def test_long_descriptions_are_cut_in_the_log(self, owner):
        project = make(owner)
        owner.patch(f"{PROJECTS}{project['id']}/", {"description": "x" * 500}, format="json")
        (change,) = history(owner, project)[:1]
        after = change["data"]["changes"]["description"][1]
        assert after == "x" * 200 + "…"

    def test_handing_on_trash_and_bulk_show_too(self, owner, dave):
        project = make(owner)
        owner.post(f"{PROJECTS}{project['id']}/owner/", {"user": "dave"}, format="json")
        owner.post(
            "/api/projects/bulk/",
            {"ids": [project["id"]], "action": "set_status", "status": "archived"},
            format="json",
        )
        events = history(owner, project)
        assert [e["action"] for e in events] == [
            "project.updated",
            "project.owner_changed",
            "project.created",
        ]
        assert events[0]["data"] == {"changes": {"status": ["active", "archived"]}, "bulk": True}

    def test_any_member_reads_it_but_only_this_projects(self, owner, dave, client_for):
        project = make(owner)
        other = make(owner, "Gemini")
        owner.patch(f"{PROJECTS}{other['id']}/", {"status": "done"}, format="json")
        events = history(client_for("dave", "acme"), project)
        assert [e["action"] for e in events] == ["project.created"]

    def test_not_another_tenants_project(self, owner, bob, client_for):
        project = make(owner)
        response = client_for("bob", "globex").get(f"{PROJECTS}{project['id']}/history/")
        assert response.status_code == 404

    def test_pages_by_cursor(self, owner, settings):
        project = make(owner)
        for i in range(3):
            owner.patch(f"{PROJECTS}{project['id']}/", {"name": f"Name {i}"}, format="json")
        first = owner.get(f"{PROJECTS}{project['id']}/history/?page_size=2").json()
        assert "next" in first and "results" in first


@pytest.mark.django_db
class TestFromReview:
    def test_a_change_past_the_cut_is_still_logged(self, owner):
        project = make(owner, description="x" * 300)
        owner.patch(
            f"{PROJECTS}{project['id']}/", {"description": "x" * 250 + "y" * 50}, format="json"
        )
        assert history(owner, project)[0]["action"] == "project.updated"

    def test_the_nightly_archive_is_in_the_history(self, owner, acme):
        from datetime import timedelta

        from django.utils import timezone

        from projects.models import Project
        from projects.tasks import archive_stale_projects

        project = make(owner, status="done")
        Project.all_tenants.filter(pk=project["id"]).update(
            updated_at=timezone.now() - timedelta(days=60)
        )
        assert archive_stale_projects(days=30) == {"acme": 1}
        event = history(owner, project)[0]
        assert event["actor"] in ("", None)
        assert event["data"] == {"changes": {"status": ["done", "archived"]}, "automatic": True}
        assert Project.all_tenants.get(pk=project["id"]).status == "archived"

    def test_restoring_under_a_new_name_says_what_it_was(self, owner):
        project = make(owner)
        owner.delete(f"{PROJECTS}{project['id']}/")
        make(owner)  # Takes the name.
        owner.post(f"{PROJECTS}{project['id']}/restore/", {"name": "Apollo 2"}, format="json")
        event = history(owner, project)[0]
        assert event["action"] == "project.restored"
        assert event["data"] == {"renamed_from": "Apollo"}
