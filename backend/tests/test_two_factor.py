"""Two-factor sign-in: TOTP, setup, the login challenge, recovery codes."""

import time

import pytest
from django.core import signing

from accounts import two_factor
from accounts.models import RecoveryCode, TwoFactor

from .conftest import PASSWORD

LOGIN = "/api/auth/login/"
LOGIN_2FA = "/api/auth/login/2fa/"
STATUS = "/api/auth/2fa/"
SETUP = "/api/auth/2fa/setup/"
CONFIRM = "/api/auth/2fa/confirm/"
DISABLE = "/api/auth/2fa/disable/"
RECOVERY = "/api/auth/2fa/recovery-codes/"


def code_now(secret, offset=0):
    return two_factor.code_at(secret, two_factor.current_step() + offset)


def enable(user):
    """Turn two-factor on for ``user`` directly; returns (secret, recovery codes)."""
    two_factor.begin_setup(user)
    secret = TwoFactor.objects.get(user=user).secret
    # Confirm with the previous step's code so the current one stays usable.
    codes = two_factor.confirm_setup(user, code_now(secret, -1))
    return secret, codes


class TestTotp:
    # RFC 6238 appendix B, SHA-1, truncated to 6 digits.
    SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # base32 of "12345678901234567890"

    @pytest.mark.parametrize(
        ("when", "expected"),
        [(59, "287082"), (1111111109, "081804"), (1234567890, "005924"), (2000000000, "279037")],
    )
    def test_matches_the_rfc_vectors(self, when, expected):
        assert two_factor.code_at(self.SECRET, when // 30) == expected

    def test_accepts_one_step_of_drift_and_never_an_old_step(self):
        now = 1234567890
        step = now // 30
        code = two_factor.code_at(self.SECRET, step - 1)
        assert two_factor.matching_step(self.SECRET, code, after=0, now=now) == step - 1
        assert two_factor.matching_step(self.SECRET, code, after=step - 1, now=now) is None
        old = two_factor.code_at(self.SECRET, step - 2)
        assert two_factor.matching_step(self.SECRET, old, after=0, now=now) is None

    @pytest.mark.parametrize("code", ["", "12345", "1234567", "abcdef"])
    def test_rejects_malformed_codes(self, code):
        assert two_factor.matching_step(self.SECRET, code, after=0) is None

    def test_tolerates_spaces(self):
        now = time.time()
        code = two_factor.code_at(self.SECRET, two_factor.current_step(now))
        assert two_factor.matching_step(self.SECRET, f"{code[:3]} {code[3:]}", 0, now)

    def test_uri_for_authenticator_apps(self):
        uri = two_factor.provisioning_uri("ABC", "alice")
        assert uri.startswith("otpauth://totp/tenantkit%3Aalice?")
        assert "secret=ABC" in uri and "issuer=tenantkit" in uri


@pytest.mark.django_db
class TestSetup:
    def test_full_setup_turns_it_on_and_signs_out_other_devices(self, alice, client_for, api):
        other = client_for("alice", "acme")
        session = client_for("alice", "acme")
        response = session.post(SETUP, {"password": PASSWORD}, format="json")
        assert response.status_code == 200
        secret = response.json()["secret"]
        assert response.json()["otpauth_uri"].startswith("otpauth://totp/")
        assert session.get(STATUS).json() == {"enabled": False, "recovery_codes_left": 0}

        response = session.post(CONFIRM, {"code": code_now(secret)}, format="json")
        assert response.status_code == 200
        body = response.json()
        assert len(body["recovery_codes"]) == 10
        assert body["access"] and body["refresh"]

        api.credentials(HTTP_AUTHORIZATION=f"Bearer {body['access']}", HTTP_X_TENANT="acme")
        assert api.get(STATUS).json() == {"enabled": True, "recovery_codes_left": 10}
        # The other device's refresh token was revoked.
        refresh = other._refresh  # set by client_for
        assert (
            api.post("/api/auth/refresh/", {"refresh": refresh}, format="json").status_code == 401
        )

    def test_setup_needs_the_password(self, alice, client_for):
        response = client_for("alice", "acme").post(SETUP, {"password": "no"}, format="json")
        assert response.status_code == 400
        assert not TwoFactor.objects.exists()

    def test_wrong_code_keeps_it_off(self, alice, client_for):
        session = client_for("alice", "acme")
        session.post(SETUP, {"password": PASSWORD}, format="json")
        assert session.post(CONFIRM, {"code": "000000"}, format="json").status_code == 400
        assert not two_factor.is_enabled(alice)

    def test_confirm_without_setup(self, alice, client_for):
        assert (
            client_for("alice", "acme").post(CONFIRM, {"code": "1"}, format="json").status_code
            == 400
        )

    def test_cannot_restart_setup_while_on(self, alice, client_for):
        session = client_for("alice", "acme")
        enable(alice)
        response = session.post(SETUP, {"password": PASSWORD}, format="json")
        assert response.status_code == 400
        assert response.json()["code"] == "already_enabled"


@pytest.mark.django_db
class TestLogin:
    def first_step(self, api, username="alice", password=PASSWORD):
        response = api.post(LOGIN, {"username": username, "password": password}, format="json")
        assert response.status_code == 200
        return response.json()

    def test_without_two_factor_nothing_changes(self, alice, api):
        assert "access" in self.first_step(api)

    def test_password_alone_gets_a_challenge_not_tokens(self, alice, api):
        enable(alice)
        body = self.first_step(api)
        assert body["two_factor_required"] is True
        assert "access" not in body and "refresh" not in body

    def test_code_completes_the_sign_in(self, alice, api):
        secret, _ = enable(alice)
        challenge = self.first_step(api)["challenge"]
        response = api.post(
            LOGIN_2FA, {"challenge": challenge, "code": code_now(secret)}, format="json"
        )
        assert response.status_code == 200
        assert response.json()["tenant"]["slug"] == "acme"
        assert "recovery_codes_left" not in response.json()

    def test_a_code_works_only_once(self, alice, api):
        secret, _ = enable(alice)
        code = code_now(secret)
        for expected in (200, 400):
            challenge = self.first_step(api)["challenge"]
            response = api.post(LOGIN_2FA, {"challenge": challenge, "code": code}, format="json")
            assert response.status_code == expected

    def test_keeps_the_requested_tenant(self, alice, api):
        secret, _ = enable(alice)
        response = api.post(
            LOGIN, {"username": "alice", "password": PASSWORD, "tenant": "globex"}, format="json"
        )
        challenge = response.json()["challenge"]
        response = api.post(
            LOGIN_2FA, {"challenge": challenge, "code": code_now(secret)}, format="json"
        )
        assert response.json()["tenant"]["slug"] == "globex"

    def test_recovery_code_works_once_and_says_how_many_are_left(self, alice, api):
        _, codes = enable(alice)
        challenge = self.first_step(api)["challenge"]
        response = api.post(
            LOGIN_2FA, {"challenge": challenge, "code": codes[0].upper()}, format="json"
        )
        assert response.status_code == 200
        assert response.json()["recovery_codes_left"] == 9
        challenge = self.first_step(api)["challenge"]
        response = api.post(LOGIN_2FA, {"challenge": challenge, "code": codes[0]}, format="json")
        assert response.status_code == 400

    def test_wrong_codes_are_limited(self, alice, api, monkeypatch):
        from rest_framework.throttling import SimpleRateThrottle

        monkeypatch.setattr(
            SimpleRateThrottle,
            "THROTTLE_RATES",
            {**SimpleRateThrottle.THROTTLE_RATES, "two_factor_failures": "2/hour"},
        )
        secret, _ = enable(alice)
        challenge = self.first_step(api)["challenge"]
        for expected in (400, 400, 429):
            response = api.post(
                LOGIN_2FA, {"challenge": challenge, "code": "000000"}, format="json"
            )
            assert response.status_code == expected
        # Even the right code waits now.
        response = api.post(
            LOGIN_2FA, {"challenge": challenge, "code": code_now(secret)}, format="json"
        )
        assert response.status_code == 429

    def test_challenge_dies_when_the_password_changes(self, alice, api):
        secret, _ = enable(alice)
        challenge = self.first_step(api)["challenge"]
        alice.set_password("another-password-77")
        alice.save()
        response = api.post(
            LOGIN_2FA, {"challenge": challenge, "code": code_now(secret)}, format="json"
        )
        assert response.status_code == 401

    def test_challenge_expires(self, alice, api, monkeypatch):
        secret, _ = enable(alice)
        challenge = self.first_step(api)["challenge"]
        monkeypatch.setattr(two_factor, "CHALLENGE_MAX_AGE", -1)
        response = api.post(
            LOGIN_2FA, {"challenge": challenge, "code": code_now(secret)}, format="json"
        )
        assert response.status_code == 401

    def test_forged_challenge(self, alice, api):
        secret, _ = enable(alice)
        forged = signing.dumps({"u": alice.pk, "t": "", "pw": "x"}, salt="other")
        response = api.post(
            LOGIN_2FA, {"challenge": forged, "code": code_now(secret)}, format="json"
        )
        assert response.status_code == 401


@pytest.mark.django_db
class TestManaging:
    def test_disable_needs_password_and_code(self, alice, client_for):
        session = client_for("alice", "acme")
        secret, _ = enable(alice)
        bad = session.post(DISABLE, {"password": PASSWORD, "code": "000000"}, format="json")
        assert bad.status_code == 400
        assert two_factor.is_enabled(alice)
        response = session.post(
            DISABLE, {"password": PASSWORD, "code": code_now(secret)}, format="json"
        )
        assert response.status_code == 204
        assert not TwoFactor.objects.exists() and not RecoveryCode.objects.exists()

    def test_new_recovery_codes_replace_the_old(self, alice, client_for):
        session = client_for("alice", "acme")
        secret, old = enable(alice)
        response = session.post(
            RECOVERY, {"password": PASSWORD, "code": code_now(secret)}, format="json"
        )
        assert response.status_code == 200
        new = response.json()["recovery_codes"]
        assert set(new).isdisjoint(old)
        assert two_factor.verify(alice, old[0]) is None
        assert two_factor.verify(alice, new[0]) == "recovery"

    def test_recovery_codes_need_two_factor_on(self, alice, client_for):
        response = client_for("alice", "acme").post(
            RECOVERY, {"password": PASSWORD, "code": "1"}, format="json"
        )
        assert response.status_code == 400

    def test_only_hashes_are_stored(self, alice):
        _, codes = enable(alice)
        stored = set(RecoveryCode.objects.values_list("code_hash", flat=True))
        assert not stored & set(codes)

    def test_admin_delete_turns_it_off(self, alice, admin_client):
        enable(alice)
        url = f"/admin/accounts/twofactor/{alice.pk}/delete/"
        assert admin_client.post(url, {"post": "yes"}).status_code == 302
        assert not two_factor.is_enabled(alice) and not RecoveryCode.objects.exists()


@pytest.mark.django_db
class TestHardening:
    def test_two_users_can_hold_the_same_recovery_code(self, alice, bob, monkeypatch):
        enable(alice)
        enable(bob)

        def same_codes_for(user):
            draws = iter(f"abcde{i:05d}" for i in range(10))
            monkeypatch.setattr(two_factor.secrets, "token_hex", lambda n: next(draws))
            return two_factor.new_recovery_codes(user)

        assert same_codes_for(alice) == same_codes_for(bob)  # No IntegrityError.
        assert two_factor.verify(alice, "abcde-00000") == "recovery"
        assert two_factor.verify(bob, "abcde-00000") == "recovery"

    def test_challenge_dies_when_two_factor_is_reset(self, alice, api):
        enable(alice)
        response = api.post(LOGIN, {"username": "alice", "password": PASSWORD}, format="json")
        challenge = response.json()["challenge"]
        two_factor.disable(alice)
        secret, _ = enable(alice)
        response = api.post(
            LOGIN_2FA, {"challenge": challenge, "code": code_now(secret)}, format="json"
        )
        assert response.status_code == 401

    def test_session_says_whether_it_is_on(self, alice, client_for):
        session = client_for("alice", "acme")
        assert session.get("/api/auth/me/").json()["user"]["two_factor"] is False
        enable(alice)
        assert session.get("/api/auth/me/").json()["user"]["two_factor"] is True

    @pytest.mark.parametrize(
        ("path", "body"),
        [
            ("/api/auth/account/delete/", {}),
            ("/api/auth/email/", {"email": "new@example.com"}),
        ],
    )
    def test_sensitive_actions_need_a_code_when_on(self, alice, client_for, path, body):
        session = client_for("alice", "acme")
        secret, _ = enable(alice)
        response = session.post(path, {"password": PASSWORD, **body}, format="json")
        assert response.status_code == 400
        assert "code" in response.json()
        response = session.post(
            path, {"password": PASSWORD, "code": "000000", **body}, format="json"
        )
        assert response.status_code == 400
        response = session.post(
            path, {"password": PASSWORD, "code": code_now(secret), **body}, format="json"
        )
        assert response.status_code in (200, 202)
