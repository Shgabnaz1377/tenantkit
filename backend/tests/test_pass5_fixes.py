"""Fixes from the fifth bug-hunt pass over the backend."""

from urllib.parse import parse_qs, urlsplit

import pytest
from celery.exceptions import Retry
from rest_framework.test import APIClient

from tenancy import tasks
from tenancy.models import Invitation, Tenant

from .conftest import _user

pytestmark = pytest.mark.django_db


def test_a_deactivated_makers_invite_link_stops_working(alice, client_for):
    owner = client_for("alice", "acme")
    body = owner.post("/api/invite-links/", {}, format="json").json()
    token = parse_qs(urlsplit(body["url"]).query)["token"][0]
    assert APIClient().get(f"/api/join/{token}/").status_code == 200
    alice.is_active = False  # An operator locks a compromised account.
    alice.save()
    assert APIClient().get(f"/api/join/{token}/").status_code == 404


def test_a_deactivated_inviters_invitation_stops_working(alice, acme, client_for, login):
    owner = client_for("alice", "acme")
    nina = _user("nina")
    assert owner.post("/api/invitations/", {"user": "nina"}, format="json").status_code == 201
    # Without a save, so the invitation stays (a save withdraws it: pass 45).
    type(alice).objects.filter(pk=alice.pk).update(is_active=False)
    session = APIClient()
    session.credentials(HTTP_AUTHORIZATION=f"Bearer {login('nina')['access']}")
    assert session.get("/api/me/invitations/").json() == []
    invitation = Invitation.all_tenants.get(tenant=acme, invitee=nina)
    response = session.post(f"/api/me/invitations/{invitation.pk}/accept/")
    assert response.status_code == 404


def test_onboarding_is_retried_after_an_error(acme, monkeypatch):
    Tenant.objects.filter(pk=acme.pk).update(onboarded_at=None)
    calls = []

    def flaky(**kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise ConnectionError("database blip")
        return []

    monkeypatch.setattr(tasks.tenant_onboarding, "send", flaky)
    # The error asks Celery for a retry (before, the task just failed)...
    with pytest.raises(Retry):
        tasks.onboard_tenant.apply(args=[acme.pk], throw=True)
    acme.refresh_from_db()
    assert acme.onboarded_at is None  # The first try was undone.
    # ...and the retry, as a worker runs it after the delay, finishes the job.
    tasks.onboard_tenant.apply(args=[acme.pk], throw=True)
    assert len(calls) == 2
    acme.refresh_from_db()
    assert acme.onboarded_at is not None
