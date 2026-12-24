"""Fixes from the fifth pass over projects and API keys."""

import pytest
from django.db import connection
from rest_framework.throttling import SimpleRateThrottle

from accounts.emails import mark_verified
from apikeys.tasks import send_expiry_warning_email
from notifications.models import Notification
from projects.models import Comment, Project
from tenancy.models import Membership, Tenant

from .conftest import _user
from .test_api_key_expiry import key_expiring_in

PROJECTS = "/api/projects/"
IMPORT = "/api/projects/import/"

pytestmark = pytest.mark.django_db


@pytest.fixture
def owner(alice, client_for):
    mark_verified(alice)
    return client_for("alice", "acme")


@pytest.fixture
def project(owner):
    return owner.post(PROJECTS, {"name": "Apollo"}, format="json").json()["id"]


@pytest.mark.skipif(connection.vendor != "postgresql", reason="SQLite lowers ASCII only")
def test_a_name_that_lowers_differently_in_python_is_still_mentioned(
    owner, acme, project, django_capture_on_commit_callbacks, mailoutbox
):
    # Capital sigmas: Python lowers the last to a final sigma, PostgreSQL doesn't.
    name = "\u039f\u0394\u03a5\u03a3\u03a3\u0395\u03a5\u03a3"
    member = _user(name, a=(acme, Membership.Role.MEMBER))
    mark_verified(member)
    with django_capture_on_commit_callbacks(execute=True):
        response = owner.post(
            f"{PROJECTS}{project}/comments/", {"body": f"Over to you, @{name}."}, format="json"
        )
    assert response.status_code == 201, response.content
    assert Notification.objects.filter(user=member, kind="mention").exists()
    assert [m.to for m in mailoutbox] == [[member.email]]


def test_a_comment_is_not_saved_when_its_notifications_fail(owner, project, monkeypatch, dave):
    from notifications import services

    def broken(*args, **kwargs):
        raise RuntimeError("database trouble")

    monkeypatch.setattr(services, "notify", broken)
    with pytest.raises(RuntimeError):
        owner.post(f"{PROJECTS}{project}/comments/", {"body": "Hi @dave"}, format="json")
    assert not Comment.all_tenants.exists()  # Not half done: the client can post again.


@pytest.fixture
def dave(acme):
    return _user("dave", a=(acme, Membership.Role.MEMBER))


def test_the_projects_download_is_rate_limited(owner, monkeypatch):
    monkeypatch.setattr(
        SimpleRateThrottle,
        "THROTTLE_RATES",
        {**SimpleRateThrottle.THROTTLE_RATES, "project_export": "2/hour"},
    )
    codes = [owner.get(f"{PROJECTS}export/").status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    assert owner.get(PROJECTS).status_code == 200  # Only the download.


def test_no_expiry_mail_for_a_tenant_closed_since(alice, acme, client_for, mailoutbox):
    mark_verified(alice)
    body = key_expiring_in(client_for("alice", "acme"), 3)
    Tenant.objects.filter(pk=acme.pk).update(is_active=False)
    assert send_expiry_warning_email(body["id"]) is False
    assert mailoutbox == []


class TestImportFiles:
    def test_a_trailing_comma_in_the_header_is_fine(self, owner):
        text = "name,description,\nApollo,To the moon,\nZeus,,\n"
        response = owner.post(IMPORT, {"csv": text}, format="json")
        assert response.status_code == 201, response.content
        assert response.json()["created"] == 2

    def test_a_very_long_description_round_trips(self, owner):
        long = "x" * 200_000  # Over the csv module's 128 KiB default.
        assert (
            owner.post(PROJECTS, {"name": "Notes", "description": long}, format="json").status_code
            == 201
        )
        exported = b"".join(owner.get(f"{PROJECTS}export/").streaming_content).decode()
        Project.all_tenants.all().delete()
        response = owner.post(IMPORT, {"csv": exported}, format="json")
        assert response.status_code == 201, response.content
        assert Project.all_tenants.get(name="Notes").description == long

    def test_a_value_under_a_blank_header_is_an_error(self, owner):
        response = owner.post(
            IMPORT, {"csv": "name,,description\nApollo,done,To the moon\n"}, format="json"
        )
        assert response.status_code == 400, response.content
        assert "column with no name" in str(response.json())
        assert not Project.all_tenants.exists()


def test_no_mention_or_invitation_mail_for_a_tenant_closed_since(
    owner, acme, project, dave, mailoutbox
):
    from projects.tasks import send_mention_emails
    from tenancy.models import Invitation
    from tenancy.tasks import send_invitation_email

    mark_verified(dave)
    comment = owner.post(f"{PROJECTS}{project}/comments/", {"body": "Hi @dave"}, format="json")
    nina = _user("nina")
    mark_verified(nina)
    owner.post("/api/invitations/", {"user": "nina"}, format="json")
    mailoutbox.clear()
    Tenant.objects.filter(pk=acme.pk).update(is_active=False)
    assert send_mention_emails(comment.json()["id"], [dave.pk]) == 0
    invitation = Invitation.all_tenants.get(invitee=nina)
    assert send_invitation_email(invitation.pk) is False
    assert mailoutbox == []
