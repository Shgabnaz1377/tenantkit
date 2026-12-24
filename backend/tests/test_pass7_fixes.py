"""Fixes from the seventh bug-hunt pass over the backend."""

from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.models import RecoveryCode, SessionCutoff
from tenancy.models import Membership
from webhooks import dispatch
from webhooks.models import Delivery, Endpoint

from .conftest import PASSWORD, _user
from .test_two_factor import enable

pytestmark = pytest.mark.django_db


def unused(user) -> int:
    return RecoveryCode.objects.filter(user=user, used_at__isnull=True).count()


class TestCodesAreOnlyUsedUpWhenTheActionHappens:
    def test_a_weak_new_password(self, alice, client_for):
        session = client_for("alice", "acme")
        _, codes = enable(alice)
        before = unused(alice)
        response = session.post(
            "/api/auth/password/",
            {"current_password": PASSWORD, "new_password": "123", "code": codes[0]},
            format="json",
        )
        assert response.status_code == 400
        assert unused(alice) == before

    def test_deleting_while_sole_owner(self, alice, acme, client_for):
        _user("bea", a=(acme, Membership.Role.MEMBER))  # So alice can't just leave.
        session = client_for("alice", "acme")
        _, codes = enable(alice)
        before = unused(alice)
        response = session.post(
            "/api/auth/account/delete/", {"password": PASSWORD, "code": codes[0]}, format="json"
        )
        assert response.status_code == 400, response.content
        assert unused(alice) == before

    def test_the_same_address_again(self, alice, client_for):
        session = client_for("alice", "acme")
        _, codes = enable(alice)
        before = unused(alice)
        response = session.post(
            "/api/auth/email/",
            {"email": alice.email, "password": PASSWORD, "code": codes[0]},
            format="json",
        )
        assert response.status_code == 400, response.content
        assert unused(alice) == before


def test_a_cut_off_token_cannot_sign_out_the_sessions_since(alice, api, login):
    old = RefreshToken.for_user(alice)
    old["iat"] = int((timezone.now() - timedelta(hours=2)).timestamp())
    SessionCutoff.objects.update_or_create(
        user=alice, defaults={"not_before": timezone.now() - timedelta(hours=1)}
    )
    current = login("alice")["refresh"]
    response = api.post(
        "/api/auth/logout/", {"refresh": str(old), "everywhere": True}, format="json"
    )
    assert response.status_code in (200, 204)
    assert api.post("/api/auth/refresh/", {"refresh": current}, format="json").status_code == 200


def test_closing_a_tenant_stops_its_waiting_webhooks(alice, acme, client_for):
    owner = client_for("alice", "acme")
    hook = owner.post(
        "/api/webhooks/",
        {"url": "https://x.example.com/", "events": ["project.created"]},
        format="json",
    ).json()
    waiting = dispatch.create(Endpoint.all_tenants.get(pk=hook["id"]), "project.created", {})
    response = owner.post(
        "/api/tenant/close/", {"slug": "acme", "password": PASSWORD}, format="json"
    )
    assert response.status_code == 204
    waiting.refresh_from_db()
    assert waiting.status == Delivery.Status.FAILED


def test_closing_can_revoke_this_devices_session(alice, client_for, login, api):
    owner = client_for("alice", "acme")
    other = login("alice", "globex")["refresh"]  # Another device: not touched.
    body = {"slug": "acme", "password": PASSWORD, "refresh": owner._refresh}
    assert owner.post("/api/tenant/close/", body, format="json").status_code == 204
    assert (
        api.post("/api/auth/refresh/", {"refresh": owner._refresh}, format="json").status_code
        == 401
    )
    assert api.post("/api/auth/refresh/", {"refresh": other}, format="json").status_code == 200


def test_closing_ignores_someone_elses_token(alice, bob, client_for, login, api):
    bobs = login("bob", "globex")["refresh"]
    owner = client_for("alice", "acme")
    body = {"slug": "acme", "password": PASSWORD, "refresh": bobs}
    assert owner.post("/api/tenant/close/", body, format="json").status_code == 204
    assert api.post("/api/auth/refresh/", {"refresh": bobs}, format="json").status_code == 200
