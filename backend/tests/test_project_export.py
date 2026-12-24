"""Projects as CSV: the list's filters, the importer's columns, and back again."""

import csv
import io
from datetime import date

import pytest

from audit.models import AuditEvent
from notifications.models import Notification
from projects.models import Project
from tenancy.context import tenant_context
from tenancy.models import Membership

from .conftest import _user

EXPORT = "/api/projects/export/"
IMPORT = "/api/projects/import/"


@pytest.fixture
def owner(alice, client_for):
    return client_for("alice", "acme")


@pytest.fixture
def dave(acme):
    return _user("dave", a=(acme, Membership.Role.MEMBER))


def read(response):
    assert response.status_code == 200, response.content
    assert response["Content-Type"] == "text/csv; charset=utf-8"
    text = b"".join(response.streaming_content).decode()
    assert text.startswith("\ufeff")
    return text, list(csv.DictReader(io.StringIO(text.removeprefix("\ufeff"))))


def make(tenant, owner, **fields):
    with tenant_context(tenant):
        return Project.objects.create(owner=owner, **fields)


@pytest.mark.django_db
class TestExport:
    def test_every_live_project_in_the_importer_columns(self, owner, alice, dave, acme):
        make(acme, alice, name="Apollo", description="To the moon", due_on=date(2027, 3, 31))
        make(acme, dave, name="Zeus", status="done")
        trashed = make(acme, alice, name="Gone")
        owner.delete(f"/api/projects/{trashed.id}/")
        response = owner.get(f"{EXPORT}?ordering=name")
        assert response["Content-Disposition"].startswith('attachment; filename="acme-projects-')
        _, rows = read(response)
        assert rows == [
            {
                "name": "Apollo",
                "description": "To the moon",
                "status": "active",
                "due_on": "2027-03-31",
                "owner": "alice",
            },
            {"name": "Zeus", "description": "", "status": "done", "due_on": "", "owner": "dave"},
        ]

    def test_each_download_is_logged_with_its_filters(self, owner, alice, acme):
        read(owner.get(f"{EXPORT}?status=done&search=ap&page=3"))
        event = AuditEvent.all_tenants.get(tenant=acme, action="project.exported")
        assert event.actor == alice and event.data == {"status": "done", "search": "ap"}

    def test_the_lists_filters_apply(self, owner, alice, dave, acme):
        make(acme, alice, name="Apollo")
        make(acme, dave, name="Zeus", status="done")
        make(acme, dave, name="Hermes")
        assert [r["name"] for r in read(owner.get(f"{EXPORT}?owner=dave&ordering=name"))[1]] == [
            "Hermes",
            "Zeus",
        ]
        assert [r["name"] for r in read(owner.get(f"{EXPORT}?status=done"))[1]] == ["Zeus"]
        assert [r["name"] for r in read(owner.get(f"{EXPORT}?search=herm"))[1]] == ["Hermes"]

    def test_only_this_tenant(self, owner, alice, acme, globex, bob):
        make(acme, alice, name="Ours")
        make(globex, bob, name="Theirs")
        assert [r["name"] for r in read(owner.get(EXPORT))[1]] == ["Ours"]

    def test_members_may_export(self, dave, acme, alice, client_for):
        make(acme, alice, name="Apollo")
        assert len(read(client_for("dave", "acme").get(EXPORT))[1]) == 1

    def test_formulas_are_defused(self, owner, alice, acme):
        make(acme, alice, name="=1+2", description="@SUM(A1)")
        _, rows = read(owner.get(EXPORT))
        assert rows[0]["name"] == "'=1+2" and rows[0]["description"] == "'@SUM(A1)"

    def test_an_owner_who_left_is_left_blank(self, owner, alice, dave, acme):
        make(acme, dave, name="Apollo")
        gone = _user("gone", a=(acme, Membership.Role.MEMBER))
        make(acme, gone, name="Zeus")
        gone.is_active = False
        gone.save()
        Membership.objects.filter(user=dave).delete()
        _, rows = read(owner.get(f"{EXPORT}?ordering=name"))
        assert [(r["name"], r["owner"]) for r in rows] == [("Apollo", ""), ("Zeus", "")]

    def test_a_header_only_file_when_nothing_matches(self, owner):
        text, rows = read(owner.get(EXPORT))
        assert rows == [] and text.strip() == "\ufeffname,description,status,due_on,owner"


@pytest.mark.django_db
class TestRoundTrip:
    def test_an_exported_file_imports_as_it_was(
        self, owner, alice, dave, acme, globex, bob, client_for
    ):
        make(acme, alice, name="=Apollo", description="Line one\nline two", due_on=date(2027, 1, 2))
        make(acme, alice, name="'=draft", description="'Tis the season")
        make(acme, alice, name="''+x", description="-1")
        make(acme, dave, name="Zeus", status="archived")
        text, _ = read(owner.get(EXPORT))
        # Into globex, where alice is a member too; dave joins it.
        Membership.objects.create(user=dave, tenant=globex, role=Membership.Role.MEMBER)
        response = client_for("alice", "globex").post(IMPORT, {"csv": text}, format="json")
        assert response.status_code == 201, response.content
        with tenant_context(globex):
            made = {p.name: p for p in Project.objects.all()}
        assert made["=Apollo"].description == "Line one\nline two"
        assert made["=Apollo"].due_on == date(2027, 1, 2) and made["=Apollo"].owner == alice
        assert made["Zeus"].status == "archived" and made["Zeus"].owner == dave
        assert made["'=draft"].description == "'Tis the season"
        assert made["''+x"].description == "-1"


@pytest.mark.django_db
class TestImportOwner:
    def test_an_owner_column_hands_each_project_on(self, owner, alice, dave, acme):
        response = owner.post(
            IMPORT, {"csv": "name,owner\nApollo,DAVE\nZeus,\nHermes,alice\n"}, format="json"
        )
        assert response.status_code == 201, response.content
        with tenant_context(acme):
            owners = dict(Project.objects.values_list("name", "owner__username"))
        assert owners == {"Apollo": "dave", "Zeus": "alice", "Hermes": "alice"}
        handed = AuditEvent.all_tenants.filter(tenant=acme, action="project.owner_changed")
        assert [e.data for e in handed] == [{"from": "alice", "to": "dave"}]
        told = Notification.objects.filter(user=dave, kind="project_assigned")
        assert told.count() == 1

    @pytest.mark.parametrize("name", ["nobody", "bob", "gone"])
    def test_the_owner_must_be_an_active_member(self, owner, acme, bob, name):
        gone = _user("gone", a=(acme, Membership.Role.MEMBER))
        gone.is_active = False
        gone.save()
        response = owner.post(IMPORT, {"csv": f"name,owner\nApollo,{name}\n"}, format="json")
        assert response.status_code == 400
        assert response.json()["rows"][0]["errors"] == [
            "The owner must be an active member of this tenant."
        ]
        with tenant_context(acme):
            assert not Project.objects.exists()


@pytest.mark.parametrize(
    ("stored", "cell"),
    [
        ("Apollo", "Apollo"),
        ("'Tis", "'Tis"),
        ("=1+2", "'=1+2"),
        ("'=1+2", "''=1+2"),
        ("''@x", "'''@x"),
        ("", ""),
    ],
)
def test_escaping_round_trips(stored, cell):
    from projects.csv_export import safe, unsafe

    assert safe(stored) == cell
    assert unsafe(cell) == stored
