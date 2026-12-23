"""Logout (refresh-token revocation) and rate limits on the token endpoints."""

from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.throttling import SimpleRateThrottle

from .conftest import PASSWORD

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

    def test_sign_out_everywhere_after_the_account_was_deleted(self, alice, login, api):
        refresh = login("alice")["refresh"]
        alice.delete()
        response = api.post(LOGOUT, {"refresh": refresh, "everywhere": True}, format="json")
        assert response.status_code == 204

    def test_flush_expired_tokens_task_runs(self, db):
        from accounts.tasks import flush_expired_tokens

        flush_expired_tokens.delay()  # eager in tests; must not raise


@pytest.fixture
def tight_limits(monkeypatch):
    monkeypatch.setattr(
        SimpleRateThrottle,
        "THROTTLE_RATES",
        {"auth_ip": "5/min", "auth_user_failures": "3/min", "auth_refresh": "8/min"},
    )


def _attempt(api, username, ip="10.0.0.1", password="wrong"):
    return api.post(
        LOGIN, {"username": username, "password": password}, format="json", REMOTE_ADDR=ip
    )


@pytest.mark.django_db
@pytest.mark.usefixtures("tight_limits")
class TestThrottling:
    def test_repeated_failures_for_one_user_are_throttled(self, alice, api):
        # Different IPs every time: only the per-username limit can catch this.
        codes = [_attempt(api, "alice", ip=f"10.0.0.{i}").status_code for i in range(4)]
        assert codes == [401, 401, 401, 429]

    def test_throttled_user_gets_429_even_with_the_right_password(self, alice, api):
        for i in range(3):
            _attempt(api, "alice", ip=f"10.0.4.{i}")
        assert _attempt(api, "alice", ip="10.0.4.9", password=PASSWORD).status_code == 429

    def test_successful_logins_do_not_use_up_the_budget(self, alice, api):
        # A stranger can't lock alice out by logging in as... alice. And her own
        # frequent sign-ins (new devices, tabs) never count against her.
        codes = [
            _attempt(api, "alice", ip=f"10.0.5.{i}", password=PASSWORD).status_code
            for i in range(5)
        ]
        assert codes == [200] * 5
        assert _attempt(api, "alice", ip="10.0.5.9").status_code == 401

    def test_username_limit_ignores_case(self, alice, api):
        names = ["alice", "ALICE", "Alice", "aLiCe"]
        codes = [_attempt(api, n, ip=f"10.0.1.{i}").status_code for i, n in enumerate(names)]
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

    def test_refresh_has_its_own_higher_limit(self, alice, login, api):
        # Five logins use up the strict sign-in budget for this IP...
        refresh = None
        for _ in range(5):
            refresh = api.post(
                LOGIN,
                {"username": "alice", "password": PASSWORD},
                format="json",
                REMOTE_ADDR="10.0.3.1",
            ).json()["refresh"]
        # ...but refreshing from the same IP still works, up to its own limit.
        codes = [
            api.post(
                REFRESH, {"refresh": refresh}, format="json", REMOTE_ADDR="10.0.3.1"
            ).status_code
            for _ in range(9)
        ]
        assert codes == [200] * 8 + [429]

    def test_attempts_in_flight_are_counted_before_they_finish(self, alice):
        # Review finding: counting only after a failure let parallel guesses all
        # pass the check. Each attempt now reserves its slot up front.
        from rest_framework.test import APIRequestFactory

        from accounts.throttles import LoginFailureThrottle

        factory = APIRequestFactory()

        def request():
            from rest_framework.parsers import JSONParser
            from rest_framework.request import Request

            raw = factory.post(LOGIN, {"username": "alice", "password": "x"}, format="json")
            return Request(raw, parsers=[JSONParser()])

        in_flight = [LoginFailureThrottle() for _ in range(4)]
        allowed = [t.allow_request(request(), None) for t in in_flight]
        assert allowed == [True, True, True, False]

    def test_successful_attempts_hand_their_slot_back(self, alice, api):
        for i in range(5):  # Right password; not a guess, so never counted.
            _attempt(api, "alice", ip=f"10.0.6.{i}", password=PASSWORD)
        codes = [_attempt(api, "alice", ip=f"10.0.7.{i}").status_code for i in range(4)]
        assert codes == [401, 401, 401, 429]

    def test_authenticated_api_is_not_throttled(self, alice, client_for):
        client = client_for("alice", "acme")
        assert all(client.get("/api/projects/").status_code == 200 for _ in range(10))


@pytest.mark.django_db
class TestSignOutEverywhereCutoff:
    def test_covers_tokens_the_blacklist_never_saw(self, alice, login, api, monkeypatch):
        from rest_framework_simplejwt.token_blacklist.models import OutstandingToken

        old = login("alice")["refresh"]
        # Simulate a token minted before token_blacklist was installed.
        OutstandingToken.objects.all().delete()
        current = login("alice")["refresh"]

        # The cutoff lands in a later second than the tokens' iat.
        later = timezone.now() + timedelta(seconds=2)
        monkeypatch.setattr("accounts.serializers.timezone.now", lambda: later)
        response = api.post(LOGOUT, {"refresh": current, "everywhere": True}, format="json")
        assert response.status_code == 204
        refused = api.post(REFRESH, {"refresh": old}, format="json")
        assert refused.status_code == 401

    def test_new_sign_in_after_cutoff_works(self, alice, login, api):
        current = login("alice")["refresh"]
        api.post(LOGOUT, {"refresh": current, "everywhere": True}, format="json")
        fresh = login("alice")["refresh"]
        assert api.post(REFRESH, {"refresh": fresh}, format="json").status_code == 200

    def test_cutoff_is_per_user(self, alice, bob, login, api):
        bobs = login("bob")["refresh"]
        api.post(LOGOUT, {"refresh": login("alice")["refresh"], "everywhere": True}, format="json")
        assert api.post(REFRESH, {"refresh": bobs}, format="json").status_code == 200
