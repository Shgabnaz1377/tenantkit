"""Fixes from a bug hunt in projects: races, stray filters, mentions, jobs, admin."""

from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.generics import GenericAPIView

from audit.models import AuditEvent
from projects.mentions import names_in
from projects.models import Project
from projects.tasks import archive_stale_projects
from tenancy.context import tenant_context
from tenancy.models import Membership

from .conftest import _user

PROJECTS = "/api/projects/"


@pytest.fixture
def owner(alice, client_for):
    return client_for("alice", "acme")


def make(session, name="Apollo"):
    response = session.post(PROJECTS, {"name": name}, format="json")
    assert response.status_code == 201, response.content
    return response.json()


@pytest.fixture
def meanwhile(monkeypatch):
    """Run ``change(pk)`` between the permission check and the lock: what another
    request committing at that moment looks like."""

    def install(change):
        real = GenericAPIView.get_object

        def get_object(view):
            project = real(view)
            change(project.pk)
            return project

        monkeypatch.setattr(GenericAPIView, "get_object", get_object)

    return install


@pytest.mark.django_db
class TestRaces:
    def test_a_project_trashed_meanwhile_is_a_404_not_a_500(self, owner, meanwhile):
        project = make(owner)
        meanwhile(lambda pk: Project.all_tenants.filter(pk=pk).update(deleted_at=timezone.now()))
        response = owner.patch(f"{PROJECTS}{project['id']}/", {"name": "B"}, format="json")
        assert response.status_code == 404

    def test_a_project_handed_on_meanwhile_is_checked_again(
        self, owner, acme, client_for, meanwhile
    ):
        _user("dave", a=(acme, Membership.Role.MEMBER))
        dave = client_for("dave", "acme")
        project = make(dave)
        alice = Membership.objects.get(tenant=acme, user__username="alice").user
        # An admin hands dave's project to alice while dave's delete waits.
        meanwhile(lambda pk: Project.all_tenants.filter(pk=pk).update(owner=alice))
        assert dave.delete(f"{PROJECTS}{project['id']}/").status_code == 403
        assert Project.all_tenants.get(pk=project["id"]).deleted_at is None

    def test_purge_does_not_delete_a_project_restored_meanwhile(self, owner, meanwhile):
        project = make(owner)
        assert owner.delete(f"{PROJECTS}{project['id']}/").status_code == 204
        meanwhile(lambda pk: Project.all_tenants.filter(pk=pk).update(deleted_at=None))
        assert owner.post(f"{PROJECTS}{project['id']}/purge/").status_code == 404
        assert Project.all_tenants.filter(pk=project["id"]).exists()

    def test_restore_of_a_project_purged_meanwhile_is_a_404(self, owner, meanwhile):
        project = make(owner)
        assert owner.delete(f"{PROJECTS}{project['id']}/").status_code == 204
        meanwhile(lambda pk: Project.all_tenants.filter(pk=pk).delete())
        assert owner.post(f"{PROJECTS}{project['id']}/restore/").status_code == 404


@pytest.mark.django_db
class TestStrayParameters:
    def test_history_ignores_ordering(self, owner):
        project = make(owner)
        owner.patch(f"{PROJECTS}{project['id']}/", {"name": "B"}, format="json")
        for ordering in ("name", "-status", "created_at"):
            response = owner.get(f"{PROJECTS}{project['id']}/history/?ordering={ordering}")
            assert response.status_code == 200, ordering
            actions = [e["action"] for e in response.json()["results"]]
            assert actions == ["project.updated", "project.created"]

    def test_list_filters_do_not_hide_one_project(self, owner):
        project = make(owner)  # Active, no due date.
        url = f"{PROJECTS}{project['id']}/"
        for query in ("?status=done", "?owner=nobody", "?due=overdue"):
            assert owner.get(url + query).status_code == 200, query
        response = owner.patch(url + "?status=done", {"description": "x"}, format="json")
        assert response.status_code == 200
        # The list still filters.
        assert owner.get(f"{PROJECTS}?status=done").json()["results"] == []


@pytest.mark.parametrize(
    ("body", "known", "names"),
    [
        ("@bob- look", {"bob", "bob-"}, {"bob-"}),
        ("@bob- look", {"bob"}, {"bob"}),
        ("thanks @dave.", {"dave."}, {"dave."}),
        ("thanks @dave.", set(), {"dave"}),
        ("thanks @dave.", None, {"dave"}),
    ],
)
def test_a_trailing_dot_or_dash_is_kept_when_someone_has_it(body, known, names):
    assert names_in(body, known) == names


@pytest.mark.django_db
def test_mentions_reach_the_member_named_exactly(owner, acme):
    bob = _user("bob-", a=(acme, Membership.Role.MEMBER))
    plain = _user("bobby", a=(acme, Membership.Role.MEMBER))
    project = make(owner)
    owner.post(f"{PROJECTS}{project['id']}/comments/", {"body": "@bob- see"}, format="json")
    from notifications.models import Notification

    notified = set(Notification.objects.filter(kind="mention").values_list("user_id", flat=True))
    assert notified == {bob.pk}
    assert plain.pk not in notified


@pytest.mark.django_db
def test_one_failing_tenant_does_not_stop_the_nightly_archive(acme, globex, monkeypatch):
    for tenant in (acme, globex):
        with tenant_context(tenant):
            project = Project.objects.create(name="Old", status=Project.Status.DONE)
        Project.all_tenants.filter(pk=project.pk).update(
            updated_at=timezone.now() - timedelta(days=90)
        )
    import audit.log

    real = audit.log.record

    def record(tenant, *args, **kwargs):
        if tenant.pk == min(acme.pk, globex.pk):
            raise RuntimeError("boom")
        return real(tenant, *args, **kwargs)

    monkeypatch.setattr(audit.log, "record", record)
    result = archive_stale_projects(days=30)
    later = acme if acme.pk > globex.pk else globex
    assert result == {later.slug: 1}
    earlier = globex if later == acme else acme
    # The failed tenant's change was rolled back, so the next run tries again.
    assert Project.all_tenants.get(tenant=earlier).status == "done"
    assert not AuditEvent.all_tenants.filter(tenant=earlier, action="project.updated").exists()


@pytest.mark.django_db
def test_the_admin_refuses_a_name_clash_with_a_form_error(admin_client, acme):
    with tenant_context(acme):
        Project.objects.create(name="Beta")
        alpha = Project.objects.create(name="Alpha")
    url = f"/admin/projects/project/{alpha.pk}/change/"
    form = admin_client.get(url).context["adminform"].form
    data = {k: v for k, v in form.initial.items() if v is not None and k in form.fields}
    data.update(name="beta", status="active")
    response = admin_client.post(url, data)
    assert response.status_code == 200
    assert "Another live project in this tenant has this name." in response.content.decode()
    assert Project.all_tenants.get(pk=alpha.pk).name == "Alpha"
    # And a save without a clash goes through.
    data.update(name="Gamma")
    assert admin_client.post(url, data).status_code == 302
    assert Project.all_tenants.get(pk=alpha.pk).name == "Gamma"
