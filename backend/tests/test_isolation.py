"""Tenant A must never be able to read or touch tenant B's data."""

import pytest

from projects.models import Project
from tenancy.context import (
    CrossTenantWriteError,
    TenantNotSetError,
    get_current_tenant,
    tenant_context,
)


@pytest.fixture
def projects(acme, globex):
    with tenant_context(acme):
        acme_project = Project.objects.create(name="Rocket skates")
    with tenant_context(globex):
        globex_project = Project.objects.create(name="Shipping lanes")
    return acme_project, globex_project


@pytest.mark.django_db
class TestScopedManager:
    def test_queries_fail_closed_without_tenant(self, projects):
        with pytest.raises(TenantNotSetError):
            list(Project.objects.all())

    def test_queries_only_see_active_tenant(self, acme, globex, projects):
        with tenant_context(acme):
            assert list(Project.objects.values_list("name", flat=True)) == ["Rocket skates"]
        with tenant_context(globex):
            assert list(Project.objects.values_list("name", flat=True)) == ["Shipping lanes"]

    def test_get_by_pk_of_other_tenant_does_not_exist(self, acme, projects):
        _, globex_project = projects
        with tenant_context(acme), pytest.raises(Project.DoesNotExist):
            Project.objects.get(pk=globex_project.pk)

    def test_bulk_update_and_delete_stay_inside_tenant(self, acme, projects):
        with tenant_context(acme):
            assert Project.objects.update(status=Project.Status.DONE) == 1
            Project.objects.all().delete()
        assert Project.all_tenants.count() == 1
        assert Project.all_tenants.get().name == "Shipping lanes"

    def test_create_takes_tenant_from_context(self, acme):
        with tenant_context(acme):
            project = Project.objects.create(name="Context tenant")
        assert project.tenant == acme

    def test_create_without_tenant_fails(self, db):
        with pytest.raises(TenantNotSetError):
            Project(name="Orphan").save()

    def test_saving_other_tenants_object_fails(self, acme, projects):
        _, globex_project = projects
        globex_project.name = "Hijacked"
        with tenant_context(acme), pytest.raises(CrossTenantWriteError):
            globex_project.save()

    def test_context_is_restored_after_block(self, acme, globex):
        with tenant_context(acme):
            with tenant_context(globex):
                assert get_current_tenant() == globex
            assert get_current_tenant() == acme
        assert get_current_tenant() is None

    def test_same_name_allowed_in_different_tenants(self, acme, globex):
        with tenant_context(acme):
            Project.objects.create(name="Roadmap")
        with tenant_context(globex):
            Project.objects.create(name="Roadmap")
        assert Project.all_tenants.filter(name="Roadmap").count() == 2


@pytest.mark.django_db
class TestProjectApiIsolation:
    def test_list_shows_only_own_tenant(self, alice, bob, projects, client_for):
        response = client_for("alice", "acme").get("/api/projects/")
        assert response.status_code == 200
        assert [p["name"] for p in response.json()["results"]] == ["Rocket skates"]

        response = client_for("bob", "globex").get("/api/projects/")
        assert [p["name"] for p in response.json()["results"]] == ["Shipping lanes"]

    @pytest.mark.parametrize("method", ["get", "patch", "put", "delete"])
    def test_other_tenants_object_is_404(self, alice, projects, client_for, method):
        _, globex_project = projects
        client = client_for("alice", "acme")
        response = getattr(client, method)(
            f"/api/projects/{globex_project.pk}/", {"name": "x"}, format="json"
        )
        assert response.status_code == 404
        globex_project.refresh_from_db()
        assert globex_project.name == "Shipping lanes"

    def test_tenant_field_in_body_is_ignored(self, alice, acme, globex, client_for):
        response = client_for("alice", "acme").post(
            "/api/projects/", {"name": "Sneaky", "tenant": globex.pk}, format="json"
        )
        assert response.status_code == 201
        assert Project.all_tenants.get(name="Sneaky").tenant == acme

    def test_token_for_a_cannot_be_used_against_b(self, alice, bob, projects, login, api):
        tokens = login("alice", "acme")
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}", HTTP_X_TENANT="globex")
        response = api.get("/api/projects/")
        assert response.status_code == 401
        assert response.json()["code"] == "tenant_mismatch"

    def test_token_for_a_cannot_be_used_on_b_subdomain(self, alice, projects, login, api):
        tokens = login("alice", "acme")
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")
        response = api.get("/api/projects/", HTTP_HOST="globex.localhost")
        assert response.status_code == 401

    def test_without_tenant_header_the_token_claim_decides(self, alice, projects, login, api):
        tokens = login("alice", "globex")
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")
        response = api.get("/api/projects/")
        assert [p["name"] for p in response.json()["results"]] == ["Shipping lanes"]

    def test_non_member_cannot_get_a_token_for_tenant(self, bob, acme, api):
        response = api.post(
            "/api/auth/login/",
            {"username": "bob", "password": "correct-horse-battery", "tenant": "acme"},
            format="json",
        )
        assert response.status_code == 403

    def test_duplicate_name_check_is_per_tenant(self, alice, projects, client_for):
        client = client_for("alice", "acme")
        # Exists in globex, not in acme: allowed.
        assert client.post("/api/projects/", {"name": "Shipping lanes"}).status_code == 201
        # Exists in acme: rejected.
        response = client.post("/api/projects/", {"name": "rocket SKATES"})
        assert response.status_code == 400
        assert "name" in response.json()

    def test_context_does_not_leak_after_request(self, alice, projects, client_for):
        client_for("alice", "acme").get("/api/projects/")
        assert get_current_tenant() is None


@pytest.mark.django_db
class TestProjectCrud:
    def test_full_crud_cycle(self, alice, client_for):
        client = client_for("alice", "acme")
        created = client.post(
            "/api/projects/", {"name": "Launch", "description": "Go"}, format="json"
        )
        assert created.status_code == 201
        body = created.json()
        assert body["owner"] == "alice"
        assert body["status"] == "active"

        url = f"/api/projects/{body['id']}/"
        updated = client.patch(url, {"status": "done"}, format="json")
        assert updated.json()["status"] == "done"

        assert client.get("/api/projects/?status=done").json()["count"] == 1
        assert client.get("/api/projects/?status=active").json()["count"] == 0

        assert client.delete(url).status_code == 204
        assert client.get(url).status_code == 404

    def test_member_cannot_delete_someone_elses_project(self, alice, bob, client_for):
        bobs = client_for("bob", "globex").post("/api/projects/", {"name": "Bob's"}).json()
        # alice is only a member (not admin) of globex
        response = client_for("alice", "globex").delete(f"/api/projects/{bobs['id']}/")
        assert response.status_code == 403

    def test_anonymous_is_rejected(self, api, acme):
        assert api.get("/api/projects/", HTTP_X_TENANT="acme").status_code == 401


@pytest.mark.django_db
def test_a_crashing_view_does_not_leave_its_tenant_active(alice, client_for, monkeypatch):
    """A crash skips DRF's finalize_response; the tenant must still be reset, or the
    thread's next request would start with it active."""
    from projects.views import ProjectViewSet

    def crash(self, serializer):
        raise RuntimeError("boom")

    monkeypatch.setattr(ProjectViewSet, "perform_create", crash)
    with pytest.raises(RuntimeError):
        client_for("alice", "acme").post("/api/projects/", {"name": "x"}, format="json")
    assert get_current_tenant() is None
