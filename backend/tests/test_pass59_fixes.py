"""Fixes from the 59th bug-hunt pass (backend): a tenant that asks for two-factor
sign-in shuts its data to members without it everywhere, not only in its own
pages; and webhook rows are locked in one order."""

import pytest

from accounts.emails import mark_verified
from notifications.services import notify, visible_to
from projects.tasks import send_due_reminder_email
from tenancy.models import Tenant
from webhooks.models import Delivery, Endpoint
from webhooks.views import EndpointViewSet

from .test_due_dates import day, make
from .test_mentions import PROJECTS, commit, dave, say  # noqa: F401  (fixtures)
from .test_two_factor import enable
from .test_webhooks import HOOKS, add

pytestmark = pytest.mark.django_db


@pytest.fixture
def owner(alice, client_for):
    return client_for("alice", "acme")


def require_two_factor(tenant):
    Tenant.objects.filter(pk=tenant.pk).update(require_two_factor=True)


def test_the_inbox_hides_lines_from_a_tenant_they_are_locked_out_of(acme, dave):  # noqa: F811
    notify([dave], "role_changed", tenant=acme, data={"from": "member", "to": "admin"})
    assert len(list(visible_to(dave))) == 1
    require_two_factor(acme)
    assert list(visible_to(dave)) == []


def test_no_mention_mail_from_a_tenant_they_are_locked_out_of(
    alice,
    acme,
    owner,
    dave,  # noqa: F811
    commit,  # noqa: F811
    mailoutbox,
):
    mark_verified(alice)
    project = owner.post(PROJECTS, {"name": "Apollo"}, format="json").json()["id"]
    enable(alice)  # alice may still open acme; dave, without two-factor, may not.
    require_two_factor(acme)
    mailoutbox.clear()
    say(owner, project, "@dave a secret plan", commit)
    assert [m.to for m in mailoutbox] == []


def test_no_due_mail_from_a_tenant_they_are_locked_out_of(alice, acme, owner, mailoutbox):
    mark_verified(alice)
    project = make(owner, "Apollo", day(1))
    require_two_factor(acme)
    mailoutbox.clear()
    assert send_due_reminder_email(alice.pk, [project["id"]]) == 0
    assert mailoutbox == []


def test_the_account_export_leaves_out_a_tenant_they_are_locked_out_of(
    alice, acme, owner, client_for
):
    make(owner, "Apollo")
    globex = client_for("alice", "globex")
    require_two_factor(acme)
    export = globex.get("/api/auth/account/export/").json()
    assert "Apollo" not in str(export)


def test_a_redelivery_sees_a_turn_off_that_committed_meanwhile(owner, monkeypatch):
    hook = add(owner)
    delivery = Delivery.all_tenants.create(
        tenant_id=Endpoint.all_tenants.get(pk=hook["id"]).tenant_id,
        endpoint_id=hook["id"],
        event_type="project.created",
        payload={},
        status=Delivery.Status.FAILED,
    )
    real = EndpointViewSet.get_object

    def stale(self):
        endpoint = real(self)  # Read as on...
        Endpoint.all_tenants.filter(pk=endpoint.pk).update(is_active=False)  # ...then off.
        return endpoint

    monkeypatch.setattr(EndpointViewSet, "get_object", stale)
    response = owner.post(f"{HOOKS}{hook['id']}/deliveries/{delivery.pk}/redeliver/")
    assert response.status_code == 409, response.content
    delivery.refresh_from_db()
    assert delivery.status == Delivery.Status.FAILED
