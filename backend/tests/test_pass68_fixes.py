"""Fixes from the 68th bug-hunt pass (backend)."""

import pytest

from apikeys.models import ApiKey
from apikeys.views import ApiKeyViewSet
from audit.models import AuditEvent
from projects.models import Comment
from projects.views import CommentViewSet
from tenancy.models import InviteLink, Membership
from tenancy.views import InviteLinkViewSet

from .conftest import _user
from .test_api_keys import KEYS, make_key
from .test_invite_links import LINKS, make_link
from .test_mentions import PROJECTS, commit, say  # noqa: F401  (commit is a fixture)

pytestmark = pytest.mark.django_db


@pytest.fixture
def owner(alice, client_for):
    return client_for("alice", "acme")


def deleted_meanwhile(monkeypatch, viewset, model):
    real = viewset.get_object

    def get_object(self):
        found = real(self)
        model.all_tenants.filter(pk=found.pk).delete()  # The other request won.
        return found

    monkeypatch.setattr(viewset, "get_object", get_object)


def test_revoking_a_key_twice_at_once_logs_it_once(owner, monkeypatch):
    key = make_key(owner)
    deleted_meanwhile(monkeypatch, ApiKeyViewSet, ApiKey)
    assert owner.delete(f"{KEYS}{key['id']}/").status_code == 404
    assert not AuditEvent.all_tenants.filter(action="api_key.revoked").exists()


def test_revoking_a_link_twice_at_once_logs_it_once(owner, monkeypatch):
    link = make_link(owner, role="member", expires_in_days=7)
    deleted_meanwhile(monkeypatch, InviteLinkViewSet, InviteLink)
    assert owner.delete(f"{LINKS}{link['id']}/").status_code == 404
    assert not AuditEvent.all_tenants.filter(action="invite_link.revoked").exists()


def test_deleting_a_comment_twice_at_once_logs_it_once(
    acme,
    owner,
    client_for,
    monkeypatch,
    commit,  # noqa: F811
):
    _user("bob", a=(acme, Membership.Role.MEMBER))
    project = owner.post(PROJECTS, {"name": "Apollo"}, format="json").json()["id"]
    comment = say(client_for("bob", "acme"), project, "Hello", commit)
    deleted_meanwhile(monkeypatch, CommentViewSet, Comment)
    response = owner.delete(f"{PROJECTS}{project}/comments/{comment['id']}/")
    assert response.status_code == 404
    assert not AuditEvent.all_tenants.filter(action="comment.deleted").exists()
