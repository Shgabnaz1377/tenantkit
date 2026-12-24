"""Importing projects from CSV: every row checked, then all made or none."""

from datetime import date

import pytest

from audit.models import AuditEvent
from projects.models import Project
from tenancy.models import Membership

IMPORT = "/api/projects/import/"


@pytest.fixture
def owner(alice, client_for):
    return client_for("alice", "acme")


def send(session, text, **extra):
    return session.post(IMPORT, {"csv": text, **extra}, format="json")


@pytest.mark.django_db
class TestImport:
    def test_makes_every_row(self, owner, alice, acme):
        text = "\ufeffName,Description,Status\nApollo,To the moon,done\nZeus,,\n\n"
        response = send(owner, text)
        assert response.status_code == 201, response.content
        assert response.json()["created"] == 2
        projects = {p.name: p for p in Project.all_tenants.filter(tenant=acme)}
        assert projects["Apollo"].status == "done"
        assert projects["Apollo"].description == "To the moon"
        assert projects["Zeus"].status == "active" and projects["Zeus"].owner == alice
        events = AuditEvent.all_tenants.filter(tenant=acme, action="project.created")
        assert events.count() == 2 and all(e.data == {"import": True} for e in events)

    def test_a_dry_run_makes_nothing(self, owner):
        response = send(owner, "name\nApollo\n", dry_run=True)
        assert response.status_code == 200
        assert response.json() == {
            "dry_run": True,
            "created": 0,
            "rows": [
                {
                    "line": 2,
                    "name": "Apollo",
                    "description": "",
                    "status": "active",
                    "due_on": "",
                    "owner": "",
                    "errors": [],
                }
            ],
        }
        assert not Project.all_tenants.exists()

    def test_columns_in_any_order_and_quoted_values(self, owner):
        text = 'status,name\nARCHIVED,"Hello, world"\n'
        assert send(owner, text).status_code == 201
        project = Project.all_tenants.get()
        assert project.name == "Hello, world" and project.status == "archived"

    def test_due_dates(self, owner):
        text = "name,due_on\nApollo,2027-03-31\nGemini,\n"
        assert send(owner, text).status_code == 201
        due = dict(Project.all_tenants.values_list("name", "due_on"))
        assert due == {"Apollo": date(2027, 3, 31), "Gemini": None}

    @pytest.mark.parametrize("value", ["31/03/2027", "2027-02-30", "20270331", "soon"])
    def test_a_due_date_that_is_not_one(self, owner, value):
        response = send(owner, f"name,due_on\nApollo,{value}\n")
        assert response.status_code == 400
        (row,) = response.json()["rows"]
        assert row["errors"] == ["A due date must look like 2027-03-31 (year-month-day)."]

    def test_members_may_import(self, owner, bob, acme, client_for):
        Membership.objects.create(user=bob, tenant=acme, role="member")
        assert send(client_for("bob", "acme"), "name\nHis\n").status_code == 201


@pytest.mark.django_db
class TestRowErrors:
    def test_any_wrong_row_stops_them_all(self, owner):
        owner.post("/api/projects/", {"name": "Taken"}, format="json")
        text = "name,status\nGood,active\n,active\ntaken,active\nTwin,done\ntwin,done\nOdd,lost\n"
        response = send(owner, text)
        assert response.status_code == 400
        body = response.json()
        assert body["code"] == "invalid_rows" and body["created"] == 0
        errors = {row["line"]: row["errors"] for row in body["rows"]}
        assert errors[2] == []
        assert errors[3] == ["A name is needed."]
        assert errors[4] == ["A project with this name already exists."]
        assert errors[5] == errors[6] == ["Another line in this file has the same name."]
        assert errors[7] == ["Status must be one of: active, done, archived."]
        assert Project.all_tenants.count() == 1

    def test_a_trashed_name_is_free(self, owner):
        pk = owner.post("/api/projects/", {"name": "Old"}, format="json").json()["id"]
        owner.delete(f"/api/projects/{pk}/")
        assert send(owner, "name\nOld\n").status_code == 201

    def test_long_names_and_extra_values(self, owner):
        response = send(owner, f"name\n{'x' * 201}\nA,extra\n")
        rows = response.json()["rows"]
        assert rows[0]["errors"] == ["Names can be at most 200 characters."]
        assert rows[1]["errors"] == ["This line has more values than there are columns."]


@pytest.mark.django_db
class TestFileErrors:
    @pytest.mark.parametrize(
        ("text", "message"),
        [
            ("", "The file is empty"),
            ("name\n\n", "no projects"),
            ("title\nApollo\n", "Unknown column(s): title"),
            ("description\nx\n", "one must be 'name'"),
            ("name,Name\na,b\n", "named twice"),
        ],
    )
    def test_unreadable_files(self, owner, text, message):
        response = send(owner, text) if text else owner.post(IMPORT, {"csv": ""}, format="json")
        assert response.status_code == 400
        if text:
            assert response.json()["code"] == "unreadable_file"
            assert message in response.json()["detail"]

    def test_too_many_rows(self, owner, settings):
        settings.PROJECT_IMPORT_MAX_ROWS = 2
        response = send(owner, "name\na\nb\nc\n")
        assert response.status_code == 400 and "at most 2" in response.json()["detail"]

    def test_the_plan_limit_counts_the_whole_file(self, owner, acme, settings):
        settings.PLANS = {"two": {"label": "Two", "limits": {"projects": 2}}}
        acme.plan = "two"
        acme.save()
        for dry_run in (True, False):
            response = send(owner, "name\na\nb\nc\n", dry_run=dry_run)
            assert response.status_code == 403 and response.json()["code"] == "plan_limit"
        assert send(owner, "name\na\nb\n").status_code == 201


@pytest.mark.django_db
def test_a_retried_import_is_not_done_twice(owner):
    body = {"csv": "name\nApollo\n"}
    first = owner.post(IMPORT, body, format="json", HTTP_IDEMPOTENCY_KEY="imp-1")
    again = owner.post(IMPORT, body, format="json", HTTP_IDEMPOTENCY_KEY="imp-1")
    assert first.status_code == again.status_code == 201
    assert again["Idempotent-Replayed"] == "true"
    assert Project.all_tenants.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("where", ["create", "rename", "restore", "import"])
def test_name_checks_hold_the_tenant_lock_on_unlimited_plans(owner, acme, monkeypatch, where):
    """enforce() takes no lock without a limit, so name checks must take it themselves:
    else two requests with one name both pass, and the second fails on the constraint."""
    import projects.views

    assert acme.plan == "unlimited"
    pk = owner.post("/api/projects/", {"name": "Old"}, format="json").json()["id"]
    if where == "restore":
        owner.delete(f"/api/projects/{pk}/")
    locked = []
    monkeypatch.setattr(projects.views, "lock_tenant", lambda tenant: locked.append(tenant.pk))
    response = {
        "create": lambda: owner.post("/api/projects/", {"name": "New"}, format="json"),
        "rename": lambda: owner.patch(f"/api/projects/{pk}/", {"name": "New"}, format="json"),
        "restore": lambda: owner.post(f"/api/projects/{pk}/restore/"),
        "import": lambda: send(owner, "name\nNew\n"),
    }[where]()
    assert response.status_code in (200, 201), response.content
    assert locked == [acme.pk]
