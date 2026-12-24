"""Fixes from the third bug-hunt pass over the backend."""

import pytest
from rest_framework.throttling import SimpleRateThrottle

from accounts import two_factor
from tenancy.models import Membership
from webhooks import dispatch, net
from webhooks.models import Delivery, Endpoint

from .conftest import PASSWORD, _user
from .test_two_factor import code_now, enable

LOGIN = "/api/auth/login/"


def test_a_code_in_other_digits_is_wrong_not_a_crash():
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    arabic = "\u0661\u0662\u0663\u0664\u0665\u0666"
    fullwidth = "\uff11\uff12\uff13\uff14\uff15\uff16"
    assert two_factor.matching_step(secret, arabic, 0) is None
    assert two_factor.matching_step(secret, fullwidth, 0) is None


@pytest.mark.django_db
def test_a_numeric_username_is_limited_like_any_other(api, acme, monkeypatch):
    monkeypatch.setattr(
        SimpleRateThrottle,
        "THROTTLE_RATES",
        {**SimpleRateThrottle.THROTTLE_RATES, "auth_user_failures": "2/min"},
    )
    _user("12345", a=(acme, Membership.Role.MEMBER))
    codes = [
        api.post(LOGIN, {"username": 12345, "password": "wrong"}, format="json").status_code
        for _ in range(4)
    ]
    assert codes == [401, 401, 429, 429]


@pytest.mark.django_db
def test_tenant_closed_reaches_its_webhooks(
    alice, acme, client_for, monkeypatch, django_capture_on_commit_callbacks
):
    sent = []

    def post(url, body, headers):
        sent.append(headers["Tenantkit-Event"])
        return net.Result(status=204, body="", error="", duration_ms=1)

    monkeypatch.setattr(net, "post", post)
    owner = client_for("alice", "acme")
    hook = owner.post(
        "/api/webhooks/",
        {"url": "https://x.example.com/", "events": ["tenant.closed"]},
        format="json",
    ).json()
    with django_capture_on_commit_callbacks(execute=True):
        response = owner.post(
            "/api/tenant/close/", {"slug": "acme", "password": PASSWORD}, format="json"
        )
    assert response.status_code == 204
    delivery = Delivery.all_tenants.get(endpoint_id=hook["id"], event_type="tenant.closed")
    assert delivery.status == "succeeded"
    assert sent == ["tenant.closed"]
    # Nothing else goes out for the closed tenant.
    other = dispatch.create(Endpoint.all_tenants.get(pk=hook["id"]), "ping", {})
    assert dispatch.attempt(other.pk) is None


@pytest.mark.django_db
class TestStaleRoles:
    def test_an_owner_demoted_meanwhile_cannot_grant_owner(self, alice, acme, client_for):
        bea = _user("bea", a=(acme, Membership.Role.OWNER))
        carl = _user("carl", a=(acme, Membership.Role.MEMBER))
        session = client_for("bea", "acme")
        # Signed in as owner; demoted before this request is handled.
        Membership.objects.filter(user=bea, tenant=acme).update(role="member")
        target = Membership.objects.get(user=carl, tenant=acme)
        response = session.patch(f"/api/members/{target.pk}/", {"role": "owner"}, format="json")
        assert response.status_code in (401, 403)
        target.refresh_from_db()
        assert target.role == "member"

    def test_the_service_reads_the_actor_again(self, alice, acme):
        from rest_framework.exceptions import PermissionDenied

        from tenancy import members

        bea = _user("bea", a=(acme, Membership.Role.OWNER))
        carl = _user("carl", a=(acme, Membership.Role.MEMBER))
        actor = Membership.objects.get(user=bea, tenant=acme)  # Loaded as owner...
        Membership.objects.filter(pk=actor.pk).update(role="member")  # ...then demoted.
        target = Membership.objects.get(user=carl, tenant=acme)
        with pytest.raises(PermissionDenied):
            members.change_role(actor, target, "owner")
        with pytest.raises(PermissionDenied):
            members.remove_member(actor, target)


@pytest.mark.django_db
def test_signup_survives_a_broker_outage(api, monkeypatch, django_capture_on_commit_callbacks):
    from tenancy import tasks

    def down(*args, **kwargs):
        raise ConnectionError("broker down")

    monkeypatch.setattr(tasks.onboard_tenant, "delay", down)
    with django_capture_on_commit_callbacks(execute=True):
        response = api.post(
            "/api/auth/signup/",
            {
                "username": "zed",
                "email": "zed@example.com",
                "password": "a-long-enough-pass-1",
                "tenant_slug": "zedco",
                "tenant_name": "Zed Co",
            },
            format="json",
        )
    assert response.status_code == 201, response.content


@pytest.mark.django_db
class TestPasswordChangeWithTwoFactor:
    URL = "/api/auth/password/"
    NEW = "a-brand-new-pass-77"

    def test_needs_a_code(self, alice, client_for):
        session = client_for("alice", "acme")
        secret, _ = enable(alice)
        body = {"current_password": PASSWORD, "new_password": self.NEW}
        response = session.post(self.URL, body, format="json")
        assert response.status_code == 400 and "code" in response.json()
        alice.refresh_from_db()
        assert alice.check_password(PASSWORD)
        response = session.post(self.URL, {**body, "code": code_now(secret)}, format="json")
        assert response.status_code == 200
