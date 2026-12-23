"""Security notices by email."""

import pytest
from django.core import mail
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from accounts import two_factor
from accounts.emails import mark_verified
from accounts.models import TwoFactor
from accounts.notices import describe_agent, notify
from accounts.tokens import access_token_for

from .conftest import PASSWORD

FIREFOX = "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0"
IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Version/18.0 Safari/604.1"


@pytest.fixture
def sent(django_capture_on_commit_callbacks):
    """Run the code under test and return the subjects of the mail it sent."""

    def run(action):
        mail.outbox.clear()
        with django_capture_on_commit_callbacks(execute=True):
            action()
        return [m.subject for m in mail.outbox]

    return run


def sign_in(agent):
    return APIClient().post(
        "/api/auth/login/",
        {"username": "alice", "password": PASSWORD},
        format="json",
        HTTP_USER_AGENT=agent,
    )


@pytest.mark.django_db
class TestNewSignIn:
    def test_new_device_gets_a_notice_with_its_details(self, alice, sent):
        mark_verified(alice)
        assert sent(lambda: sign_in(FIREFOX)) == []  # Nothing to compare the first with.
        assert sent(lambda: sign_in(FIREFOX)) == []  # Same browser again.
        assert sent(lambda: sign_in(IPHONE)) == ["New sign-in to your tenantkit account"]
        body = mail.outbox[0].body
        assert "Device: Safari on iOS" in body
        assert "Address: 127.0.0.1" in body
        assert mail.outbox[0].to == [alice.email]

    def test_a_browser_update_is_not_a_new_device(self, alice, sent):
        mark_verified(alice)
        sign_in(FIREFOX)
        assert sent(lambda: sign_in(FIREFOX.replace("140.0", "141.0"))) == []

    def test_still_noticed_after_old_sessions_were_flushed(self, alice, sent):
        from rest_framework_simplejwt.token_blacklist.models import OutstandingToken

        mark_verified(alice)
        sign_in(FIREFOX)
        OutstandingToken.objects.all().delete()  # What flushexpiredtokens does, a week on.
        assert sent(lambda: sign_in(IPHONE)) == ["New sign-in to your tenantkit account"]

    def test_never_echoes_an_unknown_user_agent(self, alice, sent):
        mark_verified(alice)
        sign_in(FIREFOX)
        sent(lambda: sign_in("Support: call +1-555-0100 now"))
        assert "Device: an unknown device" in mail.outbox[0].body
        assert "555" not in mail.outbox[0].body

    def test_password_on_a_new_device_with_two_factor_on(self, alice, sent):
        mark_verified(alice)
        sign_in(FIREFOX)
        two_factor.begin_setup(alice)
        secret = TwoFactor.objects.get(user=alice).secret
        two_factor.confirm_setup(alice, two_factor.code_at(secret, two_factor.current_step()))
        subjects = sent(lambda: sign_in(IPHONE))
        assert subjects == ["Your tenantkit password was used on a new device"]
        assert sent(lambda: sign_in(IPHONE)) == []  # Once an hour at most.
        assert sent(lambda: sign_in(FIREFOX)) == []  # A known device.

    def test_not_to_an_unconfirmed_address(self, alice, sent):
        sign_in(FIREFOX)
        assert sent(lambda: sign_in(IPHONE)) == []

    def test_can_be_turned_off(self, alice, sent, settings):
        settings.SECURITY_NOTICES = False
        mark_verified(alice)
        sign_in(FIREFOX)
        assert sent(lambda: sign_in(IPHONE)) == []


@pytest.mark.django_db
class TestAccountChanges:
    def test_password_change(self, alice, client_for, sent):
        mark_verified(alice)
        session = client_for("alice", "acme")
        subjects = sent(
            lambda: session.post(
                "/api/auth/password/",
                {"current_password": PASSWORD, "new_password": "a-new-passphrase-99"},
                format="json",
            )
        )
        assert subjects == ["Your tenantkit password was changed"]

    def test_two_factor_on_off_and_new_codes(self, alice, client_for, sent):
        mark_verified(alice)
        session = client_for("alice", "acme")
        session.post("/api/auth/2fa/setup/", {"password": PASSWORD}, format="json")
        secret = TwoFactor.objects.get(user=alice).secret
        step = two_factor.current_step()
        subjects = sent(
            lambda: session.post(
                "/api/auth/2fa/confirm/",
                {"code": two_factor.code_at(secret, step - 1)},
                format="json",
            )
        )
        assert subjects == ["Two-factor sign-in is on for your tenantkit account"]
        # Turning it on signed the old session out; continue with a fresh one.
        fresh = APIClient()
        fresh.credentials(
            HTTP_AUTHORIZATION=f"Bearer {access_token_for(RefreshToken.for_user(alice), None)}"
        )
        subjects = sent(
            lambda: fresh.post(
                "/api/auth/2fa/recovery-codes/",
                {"password": PASSWORD, "code": two_factor.code_at(secret, step)},
                format="json",
            )
        )
        assert subjects == ["New recovery codes for your tenantkit account"]
        subjects = sent(
            lambda: fresh.post(
                "/api/auth/2fa/disable/",
                {"password": PASSWORD, "code": two_factor.code_at(secret, step + 1)},
                format="json",
            )
        )
        assert subjects == ["Two-factor sign-in was turned off for your tenantkit account"]

    def test_password_reset(self, alice, sent):
        from django.contrib.auth.tokens import default_token_generator
        from django.utils.encoding import force_bytes
        from django.utils.http import urlsafe_base64_encode

        mark_verified(alice)
        body = {
            "uid": urlsafe_base64_encode(force_bytes(alice.pk)),
            "token": default_token_generator.make_token(alice),
            "password": "a-new-passphrase-99",
        }
        subjects = sent(
            lambda: APIClient().post("/api/auth/password-reset/confirm/", body, format="json")
        )
        assert subjects == ["Your tenantkit password was reset"]

    def test_admin_reset_of_an_unconfirmed_setup_sends_nothing(self, alice, admin_client, sent):
        mark_verified(alice)
        two_factor.begin_setup(alice)
        url = f"/admin/accounts/twofactor/{alice.pk}/delete/"
        assert sent(lambda: admin_client.post(url, {"post": "yes"})) == []

    def test_admin_reset_of_a_real_one_is_told(self, alice, admin_client, sent):
        mark_verified(alice)
        two_factor.begin_setup(alice)
        secret = TwoFactor.objects.get(user=alice).secret
        two_factor.confirm_setup(alice, two_factor.code_at(secret, two_factor.current_step()))
        url = f"/admin/accounts/twofactor/{alice.pk}/delete/"
        subjects = sent(lambda: admin_client.post(url, {"post": "yes"}))
        assert subjects == ["Two-factor sign-in was turned off for your tenantkit account"]

    def test_unknown_kind_is_a_bug(self, alice):
        with pytest.raises(ValueError):
            notify(alice, "nope")


@pytest.mark.parametrize(
    ("agent", "expected"),
    [(FIREFOX, "Firefox on Linux"), (IPHONE, "Safari on iOS"), ("", "an unknown device")],
)
def test_describe_agent(agent, expected):
    assert describe_agent(agent) == expected
