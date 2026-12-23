"""Bulk changes to projects: all or nothing, with the same rights as one by one."""

import pytest

from audit.models import AuditEvent
from projects.models import Project
from tenancy.models import Membership

PROJECTS = "/api/projects/"
BULK = "/api/projects/bulk/"


@pytest.fixture
def owner(alice, client_for):
    return client_for("alice", "acme")


def make(session, *names):
    ids = []
    for name in names:
        response = session.post(PROJECTS, {"name": name}, format="json")
        assert response.status_code == 201, response.content
        ids.append(response.json()["id"])
    return ids


def bulk(session, **body):
    return session.post(BULK, body, format="json")


@pytest.mark.django_db
class TestBulk:
    def test_set_status(self, owner):
        ids = make(owner, "A", "B", "C")
        response = bulk(owner, ids=ids[:2] + ids[:1], action="set_status", status="done")
        assert response.status_code == 200
        assert [p["status"] for p in response.json()["results"]] == ["done", "done"]
        assert [p["version"] for p in response.json()["results"]] == [2, 2]
        statuses = dict(Project.all_tenants.values_list("name", "status"))
        assert statuses == {"A": "done", "B": "done", "C": "active"}

    def test_trash_and_restore_are_audited_one_by_one(self, owner, acme):
        ids = make(owner, "A", "B")
        assert bulk(owner, ids=ids, action="trash").status_code == 200
        assert Project.all_tenants.filter(deleted_at__isnull=False).count() == 2
        trashed = AuditEvent.all_tenants.filter(tenant=acme, action="project.trashed")
        assert trashed.count() == 2 and all(e.data["bulk"] for e in trashed)
        assert bulk(owner, ids=ids, action="restore").status_code == 200
        assert Project.all_tenants.filter(deleted_at__isnull=True).count() == 2
        assert AuditEvent.all_tenants.filter(tenant=acme, action="project.restored").count() == 2

    @pytest.mark.parametrize(
        "body",
        [
            {"ids": [], "action": "trash"},
            {"ids": list(range(1, 102)), "action": "trash"},
            {"ids": [1], "action": "explode"},
            {"ids": [1], "action": "set_status"},
            {"ids": [1], "action": "set_status", "status": "gone"},
            {"ids": ["x"], "action": "trash"},
            {"ids": [2**64], "action": "trash"},
        ],
    )
    def test_bad_input(self, owner, body):
        assert bulk(owner, **body).status_code == 400


@pytest.mark.django_db
class TestAllOrNothing:
    def test_an_unknown_id_changes_nothing(self, owner):
        ids = make(owner, "A")
        response = bulk(owner, ids=[ids[0], 9999], action="set_status", status="done")
        assert response.status_code == 404
        assert response.json() == {
            "detail": "Some projects aren't here.",
            "code": "not_found",
            "ids": [9999],
        }
        assert Project.all_tenants.get().status == "active"

    def test_another_tenants_ids_are_unknown(self, owner, bob, client_for):
        theirs = make(client_for("bob", "globex"), "Secret")
        response = bulk(owner, ids=theirs, action="trash")
        assert response.status_code == 404
        assert Project.all_tenants.get().deleted_at is None

    def test_trash_needs_the_same_rights_as_one_delete(self, owner, bob, acme, client_for):
        Membership.objects.create(user=bob, tenant=acme, role="member")
        member = client_for("bob", "acme")
        alices = make(owner, "Hers")
        bobs = make(member, "His")
        response = bulk(member, ids=alices + bobs, action="trash")
        assert response.status_code == 403 and response.json()["ids"] == alices
        assert not Project.all_tenants.filter(deleted_at__isnull=False).exists()
        assert bulk(member, ids=bobs, action="trash").status_code == 200
        # Status changes are open to every member, as for one project.
        response = bulk(member, ids=alices, action="set_status", status="done")
        assert response.status_code == 200

    def test_admins_may_trash_anyones(self, owner, bob, acme, client_for):
        Membership.objects.create(user=bob, tenant=acme, role="admin")
        alices = make(owner, "Hers")
        assert bulk(client_for("bob", "acme"), ids=alices, action="trash").status_code == 200

    def test_restore_only_takes_trashed_projects(self, owner):
        ids = make(owner, "A")
        response = bulk(owner, ids=ids, action="restore")
        assert response.status_code == 404
        assert response.json()["detail"] == "Some projects aren't in the trash."

    def test_live_projects_only_for_the_rest(self, owner):
        ids = make(owner, "A")
        bulk(owner, ids=ids, action="trash")
        assert bulk(owner, ids=ids, action="set_status", status="done").status_code == 404


@pytest.mark.django_db
class TestRestoreNames:
    def test_a_live_name_in_any_case_blocks_it(self, owner):
        old = make(owner, "Apollo")
        bulk(owner, ids=old, action="trash")
        make(owner, "APOLLO")
        response = bulk(owner, ids=old, action="restore")
        assert response.status_code == 409
        assert response.json()["code"] == "name_taken" and response.json()["ids"] == old

    def test_two_trashed_with_one_name_block_each_other(self, owner):
        first = make(owner, "Apollo")
        bulk(owner, ids=first, action="trash")
        second = make(owner, "apollo")
        bulk(owner, ids=second, action="trash")
        other = make(owner, "Zeus")
        bulk(owner, ids=other, action="trash")
        response = bulk(owner, ids=first + second + other, action="restore")
        assert response.status_code == 409
        assert response.json()["ids"] == sorted(first + second)
        assert Project.all_tenants.filter(deleted_at__isnull=True).count() == 0

    def test_the_plan_limit_counts_them_all(self, owner, acme, settings):
        ids = make(owner, "A", "B")
        bulk(owner, ids=ids, action="trash")
        settings.PLANS = {"one": {"label": "One", "limits": {"projects": 1}}}
        acme.plan = "one"
        acme.save()
        response = bulk(owner, ids=ids, action="restore")
        assert response.status_code == 403 and response.json()["code"] == "plan_limit"
        assert bulk(owner, ids=ids[:1], action="restore").status_code == 200

    def test_a_wrong_id_is_reported_before_the_plan_limit(self, owner, acme, settings):
        ids = make(owner, "A")
        bulk(owner, ids=ids, action="trash")
        make(owner, "B")
        settings.PLANS = {"one": {"label": "One", "limits": {"projects": 1}}}
        acme.plan = "one"
        acme.save()
        response = bulk(owner, ids=[*ids, 9999], action="restore")
        assert response.status_code == 404 and response.json()["ids"] == [9999]


@pytest.mark.django_db
def test_a_retried_bulk_request_is_not_done_twice(owner, acme):
    ids = make(owner, "A")
    body = {"ids": ids, "action": "trash"}
    first = owner.post(BULK, body, format="json", HTTP_IDEMPOTENCY_KEY="bulk-1")
    again = owner.post(BULK, body, format="json", HTTP_IDEMPOTENCY_KEY="bulk-1")
    assert first.status_code == again.status_code == 200
    assert again["Idempotent-Replayed"] == "true"
    assert AuditEvent.all_tenants.filter(tenant=acme, action="project.trashed").count() == 1
