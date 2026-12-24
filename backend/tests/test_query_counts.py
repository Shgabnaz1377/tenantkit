"""List endpoints must use a constant number of queries, however many rows they return.

Each test counts queries for a small and a large page and requires the same
number, which catches N+1 lookups (e.g. a serializer touching ``obj.owner``
without ``select_related``) without hard-coding fragile totals.
"""

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext

from projects.models import Project
from tenancy.context import tenant_context
from tenancy.models import Membership

from .conftest import PASSWORD, _user


def query_count(client, url) -> int:
    with CaptureQueriesContext(connection) as ctx:
        response = client.get(url)
    assert response.status_code == 200, response.content
    return len(ctx.captured_queries)


def add_projects(tenant, owner, n, start=0):
    with tenant_context(tenant):
        for i in range(start, start + n):
            Project.objects.create(name=f"p{i}", owner=owner)


def add_members(tenant, n, start=0):
    for i in range(start, start + n):
        user = get_user_model().objects.create_user(username=f"u{i}", password=PASSWORD)
        Membership.objects.create(user=user, tenant=tenant)


@pytest.mark.django_db
class TestConstantQueries:
    def test_projects(self, alice, acme, client_for):
        client = client_for("alice", "acme")
        add_projects(acme, alice, 2)
        few = query_count(client, "/api/projects/")
        add_projects(acme, alice, 30, start=2)
        assert query_count(client, "/api/projects/") == few

    def test_members(self, alice, acme, client_for):
        client = client_for("alice", "acme")
        add_members(acme, 2)
        few = query_count(client, "/api/members/")
        add_members(acme, 30, start=2)
        assert query_count(client, "/api/members/") == few

    def test_tenants(self, alice, client_for):
        from tenancy.models import Tenant

        client = client_for("alice", "acme")
        few = query_count(client, "/api/tenants/")
        for i in range(20):
            tenant = Tenant.objects.create(slug=f"t{i}", name=f"T{i}")
            Membership.objects.create(user=alice, tenant=tenant)
        assert query_count(client, "/api/tenants/") == few

    def test_audit_log(self, alice, acme, client_for):
        client = client_for("alice", "acme")
        client.post("/api/projects/", {"name": "first"}, format="json")
        few = query_count(client, "/api/audit/")
        for i in range(20):
            client.post("/api/projects/", {"name": f"more{i}"}, format="json")
        assert query_count(client, "/api/audit/") == few

    def test_me(self, alice, globex, client_for):
        client = client_for("alice", "acme")
        few = query_count(client, "/api/auth/me/")
        add_members(globex, 1)  # unrelated rows must not matter
        assert query_count(client, "/api/auth/me/") == few


PROJECTS = "/api/projects/"


@pytest.fixture
def dave(acme):
    return _user("dave", a=(acme, Membership.Role.MEMBER))


def ok(response, status=200):
    assert response.status_code == status, response.content[:300]
    return response


def grow(owner, acme, project, n, tag):
    """``n`` more of everything: members, projects (handed on, edited, commented,
    trashed), comments on ``project`` that mention dave."""
    for i in range(n):
        member = _user(f"m{tag}{i}", a=(acme, Membership.Role.MEMBER))
        body = {"name": f"P{tag}{i}", "due_on": "2027-01-01"}
        p = ok(owner.post(PROJECTS, body, format="json"), 201).json()
        ok(owner.post(f"{PROJECTS}{p['id']}/owner/", {"user": member.username}, format="json"))
        ok(owner.patch(f"{PROJECTS}{p['id']}/", {"status": "done"}, format="json"))
        ok(owner.patch(f"{PROJECTS}{project}/", {"description": f"v{tag}{i}"}, format="json"))
        comment = {"body": f"@dave {tag}{i}"}
        ok(owner.post(f"{PROJECTS}{project}/comments/", comment, format="json"), 201)
        trashed = ok(owner.post(PROJECTS, {"name": f"T{tag}{i}"}, format="json"), 201).json()
        ok(owner.delete(f"{PROJECTS}{trashed['id']}/"), 204)
        invite = {"user": f"nobody{tag}{i}@example.com"}
        ok(owner.post("/api/invitations/", invite, format="json"), 201)


def rows(session, url) -> int:
    body = session.get(url).json()
    return len(body["results"] if isinstance(body, dict) else body)


@pytest.mark.django_db
def test_every_list_with_everything_in_it(alice, dave, acme, client_for):
    """One pass over the lists that newer features feed: projects handed on and
    edited, comments with mentions, histories, the trash, invitations, an inbox."""
    owner = client_for("alice", "acme")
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
    small = [query_count(session, url) for session, url in pages]
    sizes = [rows(session, url) for session, url in pages]
    grow(owner, acme, project, 10, "b")
    # Every list really got longer, or the comparison below proves nothing.
    grown = [rows(session, url) for session, url in pages]
    assert all(after > before for before, after in zip(sizes, grown, strict=True)), (
        sizes,
        grown,
    )
    large = [query_count(session, url) for session, url in pages]
    assert dict(zip((url for _, url in pages), large, strict=True)) == dict(
        zip((url for _, url in pages), small, strict=True)
    )
