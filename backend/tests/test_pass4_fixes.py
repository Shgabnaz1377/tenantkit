"""Fixes from the fourth bug-hunt pass over the backend."""

from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from notifications import services
from projects import tasks
from projects.models import Project
from projects.names import fold
from projects.onboarding import seed_demo_projects
from tenancy.context import tenant_context
from tenancy.models import Membership

PROJECTS = "/api/projects/"
# A word-final capital sigma: Python lowers it to final sigma, PostgreSQL to plain sigma.
SIGMA_CAPS = "\u03a3\u0391\u03a3"
SIGMA_DB = "\u03c3\u03b1\u03c3"


@pytest.fixture
def owner(alice, client_for):
    return client_for("alice", "acme")


def test_names_fold_as_the_database_does(db):
    assert fold(["Apollo", "APOLLO"]) == {"Apollo": "apollo", "APOLLO": "apollo"}
    assert len(fold(f"n{i}" for i in range(1200))) == 1200  # Chunked.


@pytest.mark.django_db
@pytest.mark.skipif(connection.vendor != "postgresql", reason="SQLite lowers ASCII only")
class TestNamesInOtherScripts:
    def test_an_import_reports_the_clash(self, owner):
        assert owner.post(PROJECTS, {"name": SIGMA_DB}, format="json").status_code == 201
        response = owner.post(
            "/api/projects/import/", {"csv": f"name\n{SIGMA_CAPS}\n"}, format="json"
        )
        assert response.status_code == 400, response.content
        assert "already exists" in str(response.json())

    def test_two_lines_of_one_file_clash(self, owner):
        text = f"name\n{SIGMA_CAPS}\n{SIGMA_DB}\n"
        response = owner.post("/api/projects/import/", {"csv": text}, format="json")
        assert response.status_code == 400, response.content
        assert "same name" in str(response.json())

    def test_a_bulk_restore_reports_the_clash(self, owner):
        old = owner.post(PROJECTS, {"name": SIGMA_CAPS}, format="json").json()["id"]
        owner.post("/api/projects/bulk/", {"ids": [old], "action": "trash"}, format="json")
        assert owner.post(PROJECTS, {"name": SIGMA_DB}, format="json").status_code == 201
        response = owner.post(
            "/api/projects/bulk/", {"ids": [old], "action": "restore"}, format="json"
        )
        assert response.status_code == 409, response.content

    def test_creating_reports_the_clash(self, owner):
        assert owner.post(PROJECTS, {"name": SIGMA_DB}, format="json").status_code == 201
        response = owner.post(PROJECTS, {"name": SIGMA_CAPS}, format="json")
        assert response.status_code == 400, response.content


@pytest.mark.django_db
def test_demo_seeding_again_skips_a_renamed_project(alice, acme):
    with tenant_context(acme):
        Project.objects.create(name="giant magnet")
        seed_demo_projects(None, tenant=acme, users={"alice": alice})
        seed_demo_projects(None, tenant=acme, users={"alice": alice})
        names = list(Project.objects.values_list("name", flat=True))
    assert sorted(n.lower() for n in names) == sorted(set(n.lower() for n in names))
    assert "Giant magnet" not in names


@pytest.mark.django_db
def test_a_hand_on_during_the_reminder_run_still_reminds_the_new_owner(
    owner, alice, bob, acme, monkeypatch
):
    Membership.objects.create(user=bob, tenant=acme, role="member")
    due = (timezone.localdate() + timedelta(days=1)).isoformat()
    project = owner.post(PROJECTS, {"name": "Apollo", "due_on": due}, format="json").json()
    real = services.notify
    told = []

    def notify(users, *args, **kwargs):
        told.extend(u.username for u in users)
        # Handed on to bob while the run is busy: that clears the mark.
        Project.all_tenants.filter(pk=project["id"]).update(owner=bob, reminded_for=None)
        return real(users, *args, **kwargs)

    monkeypatch.setattr(services, "notify", notify)
    tasks.remind_due_projects()
    monkeypatch.setattr(services, "notify", real)
    assert Project.all_tenants.get(pk=project["id"]).reminded_for is None
    assert tasks.remind_due_projects() == 1  # Bob's turn.
    assert told == ["alice"]


@pytest.mark.django_db
@pytest.mark.skipif(connection.vendor != "postgresql", reason="SQLite has no row locks")
def test_creating_an_api_key_locks_before_counting(alice, client_for):
    session = client_for("alice", "acme")
    with CaptureQueriesContext(connection) as queries:
        response = session.post("/api/api-keys/", {"name": "ci"}, format="json")
    assert response.status_code == 201, response.content
    sql = [q["sql"] for q in queries.captured_queries]
    locked = next(i for i, q in enumerate(sql) if "FOR UPDATE" in q and "membership" in q)
    counted = next(i for i, q in enumerate(sql) if "COUNT(" in q and "apikey" in q)
    assert locked < counted
