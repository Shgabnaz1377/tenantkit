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

from .conftest import PASSWORD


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
