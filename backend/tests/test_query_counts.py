"""List endpoints make the same number of queries for 2 rows as for 12.

A guard against N+1 queries creeping in: each page is measured with a little
data, then again with more, and the counts must match.
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from tenancy.models import Membership

from .conftest import _user

PROJECTS = "/api/projects/"


def queries(session, url) -> int:
    with CaptureQueriesContext(connection) as ctx:
        response = session.get(url)
    assert response.status_code == 200, (url, response.content[:200])
    return len(ctx.captured_queries)


@pytest.fixture
def owner(alice, client_for):
    return client_for("alice", "acme")


@pytest.fixture
def dave(acme):
    return _user("dave", a=(acme, Membership.Role.MEMBER))


def grow(owner, acme, project, n, tag):
    """``n`` more of everything: members, projects (handed on, edited, commented,
    trashed), comments on ``project`` that mention dave."""
    for i in range(n):
        member = _user(f"m{tag}{i}", a=(acme, Membership.Role.MEMBER))
        p = owner.post(PROJECTS, {"name": f"P{tag}{i}", "due_on": "2027-01-01"}, format="json")
        p = p.json()
        owner.post(f"{PROJECTS}{p['id']}/owner/", {"user": member.username}, format="json")
        owner.patch(f"{PROJECTS}{p['id']}/", {"status": "done"}, format="json")
        owner.patch(f"{PROJECTS}{project}/", {"description": f"v{tag}{i}"}, format="json")
        owner.post(f"{PROJECTS}{project}/comments/", {"body": f"@dave {tag}{i}"}, format="json")
        trashed = owner.post(PROJECTS, {"name": f"T{tag}{i}"}, format="json").json()
        owner.delete(f"{PROJECTS}{trashed['id']}/")
        owner.post("/api/invitations/", {"user": f"nobody{tag}{i}@example.com"}, format="json")


@pytest.mark.django_db
def test_lists_do_not_grow_with_their_rows(owner, dave, acme, client_for):
    project = owner.post(PROJECTS, {"name": "Apollo"}, format="json").json()["id"]
    daves = client_for("dave", "acme")
    pages = [
        (owner, PROJECTS),
        (owner, "/api/members/"),
        (owner, f"{PROJECTS}{project}/comments/"),
        (owner, f"{PROJECTS}{project}/history/"),
        (owner, f"{PROJECTS}trash/"),
        (owner, "/api/audit/"),
        (owner, "/api/invitations/"),
        (daves, "/api/me/notifications/"),
    ]
    grow(owner, acme, project, 2, "a")
    small = [queries(session, url) for session, url in pages]
    grow(owner, acme, project, 10, "b")
    large = [queries(session, url) for session, url in pages]
    assert dict(zip((url for _, url in pages), large, strict=True)) == dict(
        zip((url for _, url in pages), small, strict=True)
    )
