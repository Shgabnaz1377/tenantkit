"""Fixes from the 72nd bug-hunt pass (backend)."""

from base64 import urlsafe_b64encode

import pytest
from django.contrib import admin
from rest_framework.exceptions import PermissionDenied

from apikeys.views import ApiKeyViewSet
from tenancy import invite_links, members
from tenancy.lifecycle import close_tenant
from tenancy.models import Invitation, Membership, Tenant

from .conftest import _user
from .test_api_keys import KEYS, make_key
from .test_invitations import dave, invite  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db
Role = Membership.Role


@pytest.fixture
def carol(acme):
    return _user("carol", a=(acme, Role.ADMIN))


def demote(membership):
    Membership.objects.filter(pk=membership.pk).update(role=Role.MEMBER)


def test_an_admin_demoted_meanwhile_cant_withdraw_an_invitation(
    alice,
    carol,
    dave,  # noqa: F811
    acme,
    client_for,
):
    invite(client_for("alice", "acme"), "dave")
    stale = Membership.objects.get(user=carol, tenant=acme)
    demote(stale)
    invitation = Invitation.all_tenants.get(tenant=acme, invitee=dave)
    with pytest.raises(PermissionDenied):
        members.revoke(stale, invitation)
    assert Invitation.all_tenants.filter(pk=invitation.pk).exists()


def test_an_admin_demoted_meanwhile_cant_make_an_invite_link(carol, acme):
    stale = Membership.objects.get(user=carol, tenant=acme)
    demote(stale)
    with pytest.raises(PermissionDenied):
        invite_links.create(stale, role=Role.MEMBER, days=7, max_uses=None, allowed_domain="")


def test_an_admin_demoted_meanwhile_cant_revoke_others_keys(
    alice, carol, acme, client_for, monkeypatch
):
    key = make_key(client_for("alice", "acme"))
    admin_session = client_for("carol", "acme")
    real = ApiKeyViewSet.get_object

    def demoted_meanwhile(self):
        found = real(self)
        demote(Membership.objects.get(user=carol, tenant=acme))
        return found

    monkeypatch.setattr(ApiKeyViewSet, "get_object", demoted_meanwhile)
    assert admin_session.delete(f"{KEYS}{key['id']}/").status_code == 403


def test_saving_a_tenant_in_the_admin_doesnt_reopen_one_closed_meanwhile(
    alice, acme, rf, admin_user
):
    model_admin = admin.site._registry[Tenant]
    request = rf.post("/")
    request.user = admin_user
    opened = Tenant.objects.get(pk=acme.pk)  # As the page loaded it.
    close_tenant(Membership.objects.get(user=alice, tenant=acme))  # Meanwhile.
    Form = model_admin.get_form(request, opened)
    data = {f: getattr(opened, f) for f in Form.base_fields if hasattr(opened, f)}
    data["name"] = "Acme Inc"
    form = Form(data=data, instance=opened)
    assert form.is_valid(), form.errors
    model_admin.save_model(request, form.save(commit=False), form, True)
    acme.refresh_from_db()
    assert acme.name == "Acme Inc"
    assert not acme.is_active
    assert acme.closed_at is not None


def test_a_trash_cursor_past_any_id_is_a_404(alice, client_for):
    cursor = urlsafe_b64encode(b"2026-01-01T00:00:00+00:00|99999999999999999999").decode()
    response = client_for("alice", "acme").get("/api/projects/trash/", {"cursor": cursor})
    assert response.status_code == 404
