"""Search/ordering on projects, bulk_create rules, OpenAPI schema, health checks."""

import pytest

from projects.models import Project
from tenancy.context import CrossTenantWriteError, TenantNotSetError, tenant_context


@pytest.fixture
def acme_projects(acme):
    with tenant_context(acme):
        Project.objects.create(name="Rocket skates", description="Fast")
        Project.objects.create(name="Anvil", description="Heavy, falls fast")
        Project.objects.create(name="Bird seed", description="Bait")


@pytest.mark.django_db
class TestProjectSearchAndOrdering:
    def names(self, client, query):
        response = client.get(f"/api/projects/{query}")
        assert response.status_code == 200, response.content
        return [p["name"] for p in response.json()["results"]]

    def test_search_matches_name_and_description(self, alice, acme_projects, client_for):
        names = self.names(client_for("alice", "acme"), "?search=fast&ordering=name")
        assert names == ["Anvil", "Rocket skates"]

    def test_search_never_crosses_tenants(self, alice, acme_projects, globex, client_for):
        with tenant_context(globex):
            Project.objects.create(name="Fast freight")
        names = self.names(client_for("alice", "globex"), "?search=fast")
        assert names == ["Fast freight"]

    def test_ordering(self, alice, acme_projects, client_for):
        client = client_for("alice", "acme")
        assert self.names(client, "?ordering=name") == ["Anvil", "Bird seed", "Rocket skates"]
        assert self.names(client, "?ordering=-name") == ["Rocket skates", "Bird seed", "Anvil"]

    def test_unknown_ordering_field_is_ignored(self, alice, acme_projects, client_for):
        # "tenant" is not in ordering_fields, so it must not be usable.
        assert len(self.names(client_for("alice", "acme"), "?ordering=tenant")) == 3


@pytest.mark.django_db
class TestBulkCreate:
    def test_takes_tenant_from_context(self, acme):
        with tenant_context(acme):
            Project.objects.bulk_create([Project(name="a"), Project(name="b")])
        assert set(Project.all_tenants.values_list("tenant__slug", flat=True)) == {"acme"}

    def test_fails_closed_without_tenant(self, db):
        with pytest.raises(TenantNotSetError):
            Project.objects.bulk_create([Project(name="orphan")])

    def test_refuses_other_tenants_rows(self, acme, globex):
        with tenant_context(acme), pytest.raises(CrossTenantWriteError):
            Project.objects.bulk_create([Project(name="sneaky", tenant=globex)])
        assert not Project.all_tenants.exists()


@pytest.mark.django_db
class TestSchemaAndHealth:
    def test_openapi_schema_is_served(self, api):
        response = api.get("/api/schema/", HTTP_ACCEPT="application/vnd.oai.openapi+json")
        assert response.status_code == 200
        schema = response.json()
        assert "/api/members/{id}/" in schema["paths"]
        assert set(schema["components"]["securitySchemes"]) == {
            "jwtAuth",
            "tenantHeader",
            "apiKeyAuth",
        }

    def test_docs_page_is_served(self, api):
        response = api.get("/api/docs/")
        assert response.status_code == 200
        assert b"swagger" in response.content.lower()

    def test_liveness(self, api):
        assert api.get("/api/health/").json() == {"status": "ok"}

    def test_readiness_checks_database(self, api):
        assert api.get("/api/health/ready/").json() == {"status": "ok", "database": "ok"}

    def test_readiness_reports_database_down(self, api, monkeypatch):
        from django.db import connection

        def broken():
            raise RuntimeError("db down")

        monkeypatch.setattr(connection, "cursor", broken)
        response = api.get("/api/health/ready/")
        assert response.status_code == 503
        assert response.json()["database"] == "down"
