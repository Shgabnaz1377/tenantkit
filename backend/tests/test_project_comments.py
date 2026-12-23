"""Comments on projects."""

import pytest
from django.contrib.auth import get_user_model

from audit.models import AuditEvent
from projects.models import Comment
from tenancy.models import Membership

from .conftest import _user
from .test_api_keys import make_key, with_key

PROJECTS = "/api/projects/"


def comments_url(pk, comment=None):
    return f"{PROJECTS}{pk}/comments/" + (f"{comment}/" if comment else "")


@pytest.fixture
def owner(alice, client_for):
    return client_for("alice", "acme")


@pytest.fixture
def member(acme, client_for):
    _user("dave", a=(acme, Membership.Role.MEMBER))
    return client_for("dave", "acme")


@pytest.fixture
def project(owner):
    response = owner.post(PROJECTS, {"name": "Apollo"}, format="json")
    assert response.status_code == 201
    return response.json()["id"]


def say(session, project, body="Hello"):
    response = session.post(comments_url(project), {"body": body}, format="json")
    assert response.status_code == 201, response.content
    return response.json()


@pytest.mark.django_db
class TestWriting:
    def test_any_member_comments_and_reads_them_oldest_first(self, owner, member, project):
        first = say(owner, project, "  Kick-off on Monday.  ")
        assert first["body"] == "Kick-off on Monday."
        assert first["author"] == "alice"
        assert first["edited_at"] is None
        say(member, project, "I'll bring the plan.")
        page = member.get(comments_url(project)).json()
        assert [c["body"] for c in page["results"]] == [
            "Kick-off on Monday.",
            "I'll bring the plan.",
        ]
        assert [c["is_yours"] for c in page["results"]] == [False, True]
        assert [c["can_delete"] for c in page["results"]] == [False, True]
        assert page["next"] is None

    def test_admins_may_delete_any(self, owner, member, project):
        say(member, project)
        (row,) = owner.get(comments_url(project)).json()["results"]
        assert row["is_yours"] is False
        assert row["can_delete"] is True

    @pytest.mark.parametrize("body", ["", "   ", "x" * 5001])
    def test_refuses_a_blank_or_huge_body(self, owner, project, body):
        response = owner.post(comments_url(project), {"body": body}, format="json")
        assert response.status_code == 400

    def test_pages_by_cursor(self, owner, project):
        for n in range(3):
            say(owner, project, f"note {n}")
        first = owner.get(comments_url(project), {"page_size": 2}).json()
        assert [c["body"] for c in first["results"]] == ["note 0", "note 1"]
        second = owner.get(first["next"]).json()
        assert [c["body"] for c in second["results"]] == ["note 2"]

    def test_only_for_live_projects_of_this_tenant(self, owner, project, client_for, bob):
        assert owner.get(comments_url(999999)).status_code == 404
        say(owner, project)
        assert owner.delete(f"{PROJECTS}{project}/").status_code == 204
        assert owner.get(comments_url(project)).status_code == 404  # In the trash.
        assert owner.post(f"{PROJECTS}{project}/restore/").status_code == 200
        assert len(owner.get(comments_url(project)).json()["results"]) == 1  # Back with it.
        other = client_for("bob", "globex")
        assert other.get(comments_url(project)).status_code == 404

    def test_with_an_api_key(self, owner, project):
        key = make_key(owner, read_only=False)["key"]
        assert (
            with_key(key)
            .post(comments_url(project), {"body": "From CI"}, format="json")
            .status_code
            == 201
        )
        assert with_key(key).get(comments_url(project)).json()["results"][0]["author"] == "alice"
        read_only = make_key(owner, name="ro", read_only=True)["key"]
        response = with_key(read_only).post(comments_url(project), {"body": "x"}, format="json")
        assert response.status_code == 403


@pytest.mark.django_db
class TestEditingAndDeleting:
    def test_the_author_edits(self, member, project):
        comment = say(member, project, "Typo hre")
        response = member.patch(
            comments_url(project, comment["id"]), {"body": "Typo here"}, format="json"
        )
        assert response.status_code == 200
        assert response.json()["body"] == "Typo here"
        assert response.json()["edited_at"] is not None

    def test_nobody_else_edits_not_even_an_owner(self, owner, member, project):
        comment = say(member, project)
        response = owner.patch(
            comments_url(project, comment["id"]), {"body": "Mine now"}, format="json"
        )
        assert response.status_code == 403
        assert Comment.all_tenants.get(pk=comment["id"]).body == "Hello"

    def test_put_is_not_offered(self, member, project):
        comment = say(member, project)
        response = member.put(comments_url(project, comment["id"]), {"body": "x"}, format="json")
        assert response.status_code == 405

    def test_the_author_deletes_without_a_log_entry(self, member, project, acme):
        comment = say(member, project)
        assert member.delete(comments_url(project, comment["id"])).status_code == 204
        assert not Comment.all_tenants.exists()
        assert not AuditEvent.all_tenants.filter(tenant=acme, action="comment.deleted").exists()

    def test_an_admin_deletes_and_it_is_logged(self, owner, member, project, acme):
        comment = say(member, project)
        assert owner.delete(comments_url(project, comment["id"])).status_code == 204
        event = AuditEvent.all_tenants.get(tenant=acme, action="comment.deleted")
        assert event.actor_username == "alice"
        assert event.data == {"author": "dave", "comment": comment["id"]}
        assert event.target_repr == "Apollo"

    def test_a_plain_member_cannot_delete_others(self, owner, member, project):
        comment = say(owner, project)
        assert member.delete(comments_url(project, comment["id"])).status_code == 403
        assert Comment.all_tenants.filter(pk=comment["id"]).exists()

    def test_a_comment_belongs_to_its_project(self, owner, project):
        other = owner.post(PROJECTS, {"name": "Gemini"}, format="json").json()["id"]
        comment = say(owner, project)
        assert (
            owner.patch(
                comments_url(other, comment["id"]), {"body": "x"}, format="json"
            ).status_code
            == 404
        )
        assert owner.delete(comments_url(other, comment["id"])).status_code == 404

    def test_deleting_the_account_keeps_the_name(self, member, project):
        say(member, project)
        get_user_model().objects.get(username="dave").delete()
        (comment,) = Comment.all_tenants.all()
        assert comment.author is None
        assert comment.author_username == "dave"

    def test_purging_the_project_deletes_its_comments(self, owner, project):
        say(owner, project)
        owner.delete(f"{PROJECTS}{project}/")
        assert owner.post(f"{PROJECTS}{project}/purge/").status_code == 204
        assert not Comment.all_tenants.exists()


@pytest.mark.django_db
class TestExport:
    def test_tenant_and_account_exports_include_them(self, owner, member, project, client_for):
        say(member, project, "Looks good")
        tenant = owner.get("/api/tenant/export/").json()
        assert tenant["comments"] == [
            {
                "project": "Apollo",
                "author": "dave",
                "body": "Looks good",
                "created_at": tenant["comments"][0]["created_at"],
                "edited_at": None,
            }
        ]
        mine = member.get("/api/auth/account/export/").json()
        assert [c["body"] for c in mine["comments_written"]] == ["Looks good"]
        assert mine["comments_written"][0]["tenant"] == "acme"
        assert owner.get("/api/auth/account/export/").json()["comments_written"] == []
