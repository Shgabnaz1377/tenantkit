"""ETags on projects: If-Match stops lost updates, If-None-Match saves a download."""

import pytest

from projects.models import Project
from tenancy.models import Membership

PROJECTS = "/api/projects/"


@pytest.fixture
def owner(alice, client_for):
    return client_for("alice", "acme")


@pytest.fixture
def project(owner):
    response = owner.post(PROJECTS, {"name": "Apollo"}, format="json")
    assert response.status_code == 201
    assert response["ETag"] == '"1"' and response.json()["version"] == 1
    return response.json()


def url(project):
    return f"{PROJECTS}{project['id']}/"


@pytest.mark.django_db
class TestVersions:
    def test_every_change_bumps_the_version(self, owner, project):
        response = owner.patch(url(project), {"status": "done"}, format="json")
        assert response.json()["version"] == 2 and response["ETag"] == '"2"'
        assert owner.get(url(project))["ETag"] == '"2"'
        assert owner.get(PROJECTS).json()["results"][0]["version"] == 2
        assert owner.delete(url(project)).status_code == 204
        restored = owner.post(f"{url(project)}restore/")
        assert restored.json()["version"] == 4 and restored["ETag"] == '"4"'

    def test_saves_that_race_both_count(self, owner, project):
        """The bump happens in the database, not from a stale copy in memory."""
        first = Project.all_tenants.get(pk=project["id"])
        second = Project.all_tenants.get(pk=project["id"])
        first.save()
        second.save()
        assert first.version == 2 and second.version == 3

    def test_the_version_cannot_be_written(self, owner, project):
        response = owner.patch(url(project), {"version": 99, "status": "done"}, format="json")
        assert response.json()["version"] == 2


@pytest.mark.django_db
class TestIfMatch:
    def test_a_current_etag_writes(self, owner, project):
        response = owner.patch(url(project), {"name": "Ares"}, format="json", HTTP_IF_MATCH='"1"')
        assert response.status_code == 200 and response.json()["name"] == "Ares"

    def test_a_stale_etag_writes_nothing_and_shows_the_current_project(self, owner, project):
        owner.patch(url(project), {"name": "Ares"}, format="json")
        response = owner.patch(url(project), {"name": "Zeus"}, format="json", HTTP_IF_MATCH='"1"')
        assert response.status_code == 412
        body = response.json()
        assert body["code"] == "stale"
        assert body["current"]["name"] == "Ares" and body["current"]["version"] == 2
        assert Project.all_tenants.get(pk=project["id"]).name == "Ares"
        assert "ETag" not in response

    @pytest.mark.parametrize("header", ['"7", "1"', "*"])
    def test_lists_and_star_match(self, owner, project, header):
        response = owner.patch(url(project), {"name": "Ares"}, format="json", HTTP_IF_MATCH=header)
        assert response.status_code == 200

    def test_weak_tags_never_match(self, owner, project):
        response = owner.patch(url(project), {"name": "Ares"}, format="json", HTTP_IF_MATCH='W/"1"')
        assert response.status_code == 412

    def test_delete_checks_it_too(self, owner, project):
        owner.patch(url(project), {"status": "done"}, format="json")
        assert owner.delete(url(project), HTTP_IF_MATCH='"1"').status_code == 412
        assert Project.all_tenants.get(pk=project["id"]).deleted_at is None
        assert owner.delete(url(project), HTTP_IF_MATCH='"2"').status_code == 204

    def test_permission_comes_before_the_precondition(self, owner, project, bob, acme, client_for):
        """Someone who may not delete learns nothing about the version."""
        Membership.objects.create(user=bob, tenant=acme, role="member")
        member = client_for("bob", "acme")
        assert member.delete(url(project), HTTP_IF_MATCH='"9"').status_code == 403

    def test_without_the_header_writes_go_through(self, owner, project):
        owner.patch(url(project), {"name": "Ares"}, format="json")
        assert owner.patch(url(project), {"name": "Zeus"}, format="json").status_code == 200


@pytest.mark.django_db
class TestIfNoneMatch:
    def test_current_copy_is_not_sent_again(self, owner, project):
        response = owner.get(url(project), HTTP_IF_NONE_MATCH='W/"1"')
        assert response.status_code == 304 and response["ETag"] == '"1"'
        assert not response.content

    def test_changed_copy_is_sent(self, owner, project):
        owner.patch(url(project), {"name": "Ares"}, format="json")
        response = owner.get(url(project), HTTP_IF_NONE_MATCH='"1"')
        assert response.status_code == 200 and response.json()["name"] == "Ares"
