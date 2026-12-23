"""Rate limits on API-key traffic, and the RateLimit headers."""

import pytest
from django.urls import get_resolver
from rest_framework.test import APIClient
from rest_framework.throttling import SimpleRateThrottle

from apikeys.throttles import API_KEY_THROTTLES
from tenancy.models import Membership

PROJECTS = "/api/projects/"


@pytest.fixture
def rates(monkeypatch):
    """Per day, so no test straddles a window boundary."""

    def set_rates(**rates):
        merged = {**SimpleRateThrottle.THROTTLE_RATES, **rates}
        monkeypatch.setattr(SimpleRateThrottle, "THROTTLE_RATES", merged)

    return set_rates


def key_for(session, name="CI"):
    body = session.post("/api/api-keys/", {"name": name}, format="json").json()
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Api-Key {body['key']}")
    return client


@pytest.mark.django_db
class TestLimits:
    def test_per_key_with_headers(self, alice, client_for, rates):
        rates(api_key="2/day", api_tenant="100/day")
        client = key_for(client_for("alice", "acme"))
        first = client.get(PROJECTS)
        assert first.status_code == 200
        assert first["RateLimit-Limit"] == "2"
        assert first["RateLimit-Remaining"] == "1"
        assert 1 <= int(first["RateLimit-Reset"]) <= 86400
        assert client.get(PROJECTS)["RateLimit-Remaining"] == "0"
        refused = client.get(PROJECTS)
        assert refused.status_code == 429
        assert refused["RateLimit-Remaining"] == "0"
        assert int(refused["Retry-After"]) >= 1

    def test_each_key_has_its_own_budget(self, alice, client_for, rates):
        rates(api_key="1/day", api_tenant="100/day")
        session = client_for("alice", "acme")
        one, two = key_for(session, "one"), key_for(session, "two")
        assert one.get(PROJECTS).status_code == 200
        assert one.get(PROJECTS).status_code == 429
        assert two.get(PROJECTS).status_code == 200

    def test_a_tenants_keys_share_one_budget(self, alice, bob, acme, client_for, rates):
        rates(api_key="100/day", api_tenant="2/day")
        Membership.objects.create(user=bob, tenant=acme, role="member")
        alices = key_for(client_for("alice", "acme"))
        bobs = key_for(client_for("bob", "acme"))
        assert alices.get(PROJECTS).status_code == 200
        response = bobs.get(PROJECTS)
        assert response.status_code == 200
        assert response["RateLimit-Limit"] == "2"  # The tighter of the two.
        assert bobs.get(PROJECTS).status_code == 429
        assert alices.get(PROJECTS).status_code == 429
        # Another tenant's keys are untouched.
        assert key_for(client_for("bob", "globex")).get(PROJECTS).status_code == 200

    def test_a_runaway_key_cannot_use_up_the_tenant(self, alice, client_for, rates):
        rates(api_key="2/day", api_tenant="3/day")
        session = client_for("alice", "acme")
        runaway, other = key_for(session, "runaway"), key_for(session, "other")
        codes = [runaway.get(PROJECTS).status_code for _ in range(6)]
        assert codes == [200, 200, 429, 429, 429, 429]
        assert other.get(PROJECTS).status_code == 200  # Its refusals didn't count.
        assert other.get(PROJECTS).status_code == 429  # Now the tenant's 3 are used.
        assert other.get(PROJECTS)["RateLimit-Limit"] == "3"

    def test_a_tenant_refusal_hands_the_keys_slot_back(self, alice, client_for, rates):
        from django.core.cache import cache

        rates(api_key="5/day", api_tenant="1/day")
        session = client_for("alice", "acme")
        first, second = key_for(session, "a"), key_for(session, "b")
        assert first.get(PROJECTS).status_code == 200
        for _ in range(3):
            assert second.get(PROJECTS).status_code == 429
        import time

        from apikeys.models import ApiKey

        b = ApiKey.all_tenants.get(name="b")
        assert cache.get(f"throttle_api_key_{b.pk}_{int(time.time() // 86400)}") == 0

    def test_signed_in_sessions_are_not_counted(self, alice, client_for, rates):
        rates(api_key="1/day", api_tenant="1/day")
        session = client_for("alice", "acme")
        responses = [session.get(PROJECTS) for _ in range(3)]
        assert {r.status_code for r in responses} == {200}
        assert "RateLimit-Limit" not in responses[0]

    def test_audit_log_and_plan_are_limited_too(self, alice, client_for, rates):
        rates(api_key="1/day", api_tenant="100/day", export="100/hour")
        client = key_for(client_for("alice", "acme"))
        assert client.get("/api/audit/").status_code == 200
        assert client.get("/api/audit/").status_code == 429
        assert client.get("/api/tenant/plan/").status_code == 429


def _views(patterns):
    for pattern in patterns:
        if hasattr(pattern, "url_patterns"):
            yield from _views(pattern.url_patterns)
        else:
            callback = pattern.callback
            cls = getattr(callback, "cls", None)
            if cls is not None:
                yield cls


def test_every_view_that_takes_api_keys_limits_them():
    takes_keys = {
        cls for cls in _views(get_resolver().url_patterns) if getattr(cls, "allow_api_keys", False)
    }
    assert takes_keys  # Projects, the audit log, the plan.
    for cls in takes_keys:
        throttles = set(
            cls().get_throttles().__class__ is list and [type(t) for t in cls().get_throttles()]
        )
        assert set(API_KEY_THROTTLES) <= throttles, cls.__name__
