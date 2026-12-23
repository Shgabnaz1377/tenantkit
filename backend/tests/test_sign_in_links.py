"""Signing in with an emailed, one-time link."""

from urllib.parse import parse_qs, urlsplit

import pytest
from django.contrib.auth import get_user_model
from django.core import signing

from accounts.emails import LINK_SALT, sign_in_link
from accounts.models import VerifiedEmail

from .conftest import PASSWORD
from .test_emails import link_params
from .test_two_factor import code_now, enable

REQUEST = "/api/auth/login/link/"
CONFIRM = "/api/auth/login/link/confirm/"
LOGIN_2FA = "/api/auth/login/2fa/"


@pytest.fixture
def commit(django_capture_on_commit_callbacks):
    return lambda: django_capture_on_commit_callbacks(execute=True)


def token_of(link: str) -> str:
    return parse_qs(urlsplit(link).query)["link"][0]


def ask(api, commit, user="alice", **extra):
    with commit():
        return api.post(REQUEST, {"user": user, **extra}, format="json")


def use(api, token, **extra):
    return api.post(CONFIRM, {"token": token, **extra}, format="json")


@pytest.mark.django_db
class TestRequest:
    def test_mails_a_link_to_the_login_page(self, alice, api, commit, mailoutbox):
        assert ask(api, commit).status_code == 202
        (message,) = mailoutbox
        assert message.to == ["alice@example.com"]
        assert message.subject == "Your tenantkit sign-in link"
        assert "http://localhost:5173/login?link=" in message.body
        assert "15 minutes" in message.body

    def test_by_email_address_too(self, alice, api, commit, mailoutbox):
        assert ask(api, commit, user="ALICE@example.com").status_code == 202
        assert len(mailoutbox) == 1

    def test_answers_the_same_for_nobody(self, alice, api, commit, mailoutbox):
        assert ask(api, commit, user="nobody").status_code == 202
        assert ask(api, commit, user="nobody@example.com").status_code == 202
        assert mailoutbox == []

    def test_no_mail_for_an_account_without_an_address(self, alice, api, commit, mailoutbox):
        alice.email = ""
        alice.save()
        assert ask(api, commit).status_code == 202
        assert mailoutbox == []

    def test_no_mail_for_an_inactive_account(self, alice, api, commit, mailoutbox):
        alice.is_active = False
        alice.save()
        assert ask(api, commit).status_code == 202
        assert mailoutbox == []

    def test_one_mail_per_cooldown(self, alice, api, commit, mailoutbox):
        ask(api, commit)
        ask(api, commit)
        assert len(mailoutbox) == 1

    def test_needs_a_user(self, api):
        assert api.post(REQUEST, {}, format="json").status_code == 400


@pytest.mark.django_db
class TestSignIn:
    def test_signs_in_once(self, alice, api, commit, mailoutbox):
        ask(api, commit)
        token = link_params(mailoutbox[0])["link"]
        response = use(api, token)
        assert response.status_code == 200, response.content
        body = response.json()
        assert body["access"] and body["refresh"]
        assert body["user"]["username"] == "alice"
        assert body["tenant"]["slug"] == "acme"  # Her first, as with a password.
        again = use(api, token)
        assert again.status_code == 401
        assert "used or expired" in again.json()["detail"]

    def test_confirms_the_address(self, api, commit, mailoutbox):
        get_user_model().objects.create_user("erin", "erin@example.com", PASSWORD)
        ask(api, commit, user="erin")
        assert not VerifiedEmail.objects.filter(user__username="erin").exists()
        assert use(api, link_params(mailoutbox[0])["link"]).status_code == 200
        assert VerifiedEmail.objects.get(user__username="erin").email == "erin@example.com"

    def test_the_tenant_asked_for_when_requesting(self, alice, api, commit, mailoutbox):
        ask(api, commit, tenant="Globex")
        response = use(api, link_params(mailoutbox[0])["link"])
        assert response.json()["tenant"]["slug"] == "globex"

    def test_the_tenant_asked_for_when_using_wins(self, alice, api, commit, mailoutbox):
        ask(api, commit, tenant="globex")
        response = use(api, link_params(mailoutbox[0])["link"], tenant="acme")
        assert response.json()["tenant"]["slug"] == "acme"

    def test_a_tenant_she_is_not_in(self, alice, api):
        from tenancy.models import Tenant

        Tenant.objects.create(slug="initech", name="Initech")
        token = token_of(sign_in_link(alice, "initech"))
        assert use(api, token).status_code == 403
        assert use(api, token, tenant="acme").status_code == 200  # Not spent by the 403.

    def test_a_password_sign_in_kills_earlier_links(self, alice, api, login):
        token = token_of(sign_in_link(alice))
        login("alice")
        assert use(api, token).status_code == 401

    def test_a_password_change_kills_it(self, alice, api):
        token = token_of(sign_in_link(alice))
        alice.set_password(PASSWORD + "-changed")
        alice.save()
        assert use(api, token).status_code == 401

    def test_an_address_change_kills_it(self, alice, api):
        token = token_of(sign_in_link(alice))
        alice.email = "alice@elsewhere.example"
        alice.save()
        assert use(api, token).status_code == 401

    def test_a_removed_address_kills_it(self, alice, api):
        token = token_of(sign_in_link(alice))
        alice.email = ""
        alice.save()
        assert use(api, token).status_code == 401

    def test_an_inactive_account(self, alice, api):
        token = token_of(sign_in_link(alice))
        alice.is_active = False
        alice.save()
        assert use(api, token).status_code == 401

    def test_expires(self, alice, api, settings):
        token = token_of(sign_in_link(alice))
        settings.SIGN_IN_LINK_TIMEOUT = -1
        assert use(api, token).status_code == 401

    @pytest.mark.parametrize("token", ["", "nonsense", "a" * 2000])
    def test_garbage(self, alice, api, token):
        assert use(api, token).status_code in (400, 401)

    def test_a_token_signed_for_something_else(self, alice, api):
        forged = signing.dumps({"u": alice.pk, "s": "x"}, salt="something-else")
        assert use(api, forged).status_code == 401
        no_stamp = signing.dumps({"u": alice.pk}, salt=LINK_SALT)
        assert use(api, no_stamp).status_code == 401


@pytest.mark.django_db
class TestWithTwoFactor:
    def test_still_asks_for_a_code(self, alice, api):
        secret, _ = enable(alice)
        token = token_of(sign_in_link(alice))
        body = use(api, token).json()
        assert body["two_factor_required"] is True
        assert "access" not in body
        done = api.post(
            LOGIN_2FA, {"challenge": body["challenge"], "code": code_now(secret)}, format="json"
        )
        assert done.status_code == 200
        assert done.json()["access"]
        # Finishing the sign-in spends the link.
        assert use(api, token).status_code == 401
