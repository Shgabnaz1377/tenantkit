"""Logout (refresh-token revocation) and rate limits on the token endpoints."""

import pytest
from rest_framework.throttling import SimpleRateThrottle

REFRESH = "/api/auth/refresh/"
LOGOUT = "/api/auth/logout/"
LOGIN = "/api/auth/login/"


@pytest.mark.django_db
class TestLogout:
    def test_logout_revokes_refresh_token(self, alice, login, api):
        refresh = login("alice")["refresh"]
        assert api.post(LOGOUT, {"refresh": refresh}, format="json").status_code == 204
        response = api.post(REFRESH, {"refresh": refresh}, format="json")
        assert response.status_code == 401

    def test_logout_leaves_other_sessions_alone(self, alice, login, api):
        laptop = login("alice")["refresh"]
        phone = login("alice")["refresh"]
        api.post(LOGOUT, {"refresh": laptop}, format="json")
        assert api.post(REFRESH, {"refresh": phone}, format="json").status_code == 200

    def test_logout_everywhere_revokes_every_session(self, alice, bob, login, api):
        laptop = login("alice")["refresh"]
        phone = login("alice")["refresh"]
        bobs = login("bob")["refresh"]
        response = api.post(LOGOUT, {"refresh": laptop, "everywhere": True}, format="json")
        assert response.status_code == 204
        assert api.post(REFRESH, {"refresh": phone}, format="json").status_code == 401
        assert api.post(REFRESH, {"refresh": bobs}, format="json").status_code == 200

    @pytest.mark.parametrize("token", ["not-a-jwt", ""])
    def test_invalid_token_is_not_an_error(self, db, api, token):
        # RFC 7009: revoking an invalid token succeeds; the token is unusable either way.
        expected = 204 if token else 400
        assert api.post(LOGOUT, {"refresh": token}, format="json").status_code == expected

    def test_logout_twice_is_fine(self, alice, login, api):
        refresh = login("alice")["refresh"]
        api.post(LOGOUT, {"refresh": refresh}, format="json")
        assert api.post(LOGOUT, {"refresh": refresh}, format="json").status_code == 204

    def test_flush_expired_tokens_task_runs(self, db):
        from accounts.tasks import flush_expired_tokens

        flush_expired_tokens.delay()  # eager in tests; must not raise


@pytest.fixture
def tight_limits(monkeypatch):
    monkeypatch.setattr(
        SimpleRateThrottle, "THROTTLE_RATES", {"auth_ip": "5/min", "auth_user": "3/min"}
    )


def _attempt(api, username, ip="10.0.0.1"):
    return api.post(
        LOGIN, {"username": username, "password": "wrong"}, format="json", REMOTE_ADDR=ip
    )


@pytest.mark.django_db
@pytest.mark.usefixtures("tight_limits")
class TestThrottling:
    def test_repeated_failures_for_one_user_are_throttled(self, alice, api):
        # Different IPs every time: only the per-username limit can catch this.
        codes = [_attempt(api, "alice", ip=f"10.0.0.{i}").status_code for i in range(4)]
        assert codes == [401, 401, 401, 429]

    def test_username_limit_ignores_case(self, alice, api):
        codes = [
            _attempt(api, name, ip=f"10.0.1.{i}").status_code
            for i, name in enumerate(["alice", "ALICE", "Alice", "aLiCe"])
        ]
        assert codes[-1] == 429

    def test_one_ip_trying_many_users_is_throttled(self, db, api):
        codes = [_attempt(api, f"user{i}").status_code for i in range(6)]
        assert codes == [401] * 5 + [429]

    def test_throttled_response_says_when_to_retry(self, alice, api):
        for i in range(3):
            _attempt(api, "alice", ip=f"10.0.2.{i}")
        response = _attempt(api, "alice", ip="10.0.2.9")
        assert response.status_code == 429
        assert int(response["Retry-After"]) > 0

    def test_refresh_is_ip_throttled(self, db, api):
        codes = [
            api.post(REFRESH, {"refresh": "x"}, format="json", REMOTE_ADDR="10.0.3.1").status_code
            for _ in range(6)
        ]
        assert codes[-1] == 429

    def test_authenticated_api_is_not_throttled(self, alice, client_for):
        client = client_for("alice", "acme")
        assert all(client.get("/api/projects/").status_code == 200 for _ in range(10))
