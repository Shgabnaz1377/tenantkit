"""My account: changing the password and the email address."""

from urllib.parse import parse_qs, urlsplit

import pytest
from django.contrib.auth import get_user_model
from rest_framework.throttling import SimpleRateThrottle

from accounts.emails import is_verified

from .conftest import PASSWORD

PASSWORD_URL = "/api/auth/password/"
EMAIL_URL = "/api/auth/email/"
CONFIRM_URL = "/api/auth/email/confirm/"
REFRESH = "/api/auth/refresh/"
NEW_PASSWORD = "a-much-better-passphrase-42"


@pytest.fixture
def commit(django_capture_on_commit_callbacks):
    return lambda: django_capture_on_commit_callbacks(execute=True)


def link_to(mailoutbox, address):
    return next(m for m in mailoutbox if m.to == [address])


def token_in(message) -> str:
    url = next(word for word in message.body.split() if word.startswith("http"))
    return parse_qs(urlsplit(url).query)["token"][0]


@pytest.mark.django_db
class TestChangePassword:
    def change(self, client, current=PASSWORD, new=NEW_PASSWORD):
        body = {"current_password": current, "new_password": new}
        return client.post(PASSWORD_URL, body, format="json")

    def test_changes_it_and_keeps_this_device_signed_in(self, alice, api, login, client_for):
        other_device = login("alice")["refresh"]
        response = self.change(client_for("alice", "acme"))
        assert response.status_code == 200
        session = response.json()
        assert session["tenant"]["slug"] == "acme"
        # This device's new refresh token works; the other device is signed out.
        assert api.post(REFRESH, {"refresh": session["refresh"]}, format="json").status_code == 200
        assert api.post(REFRESH, {"refresh": other_device}, format="json").status_code == 401
        assert login("alice", password=NEW_PASSWORD)["access"]

    def test_wrong_current_password_is_refused(self, alice, client_for):
        response = self.change(client_for("alice", "acme"), current="wrong")
        assert response.status_code == 400
        assert "current_password" in response.json()
        alice.refresh_from_db()
        assert alice.check_password(PASSWORD)

    def test_weak_new_password_is_refused(self, alice, client_for):
        response = self.change(client_for("alice", "acme"), new="123")
        assert response.status_code == 400
        assert "new_password" in response.json()

    def test_guessing_the_current_password_is_limited(self, alice, client_for, monkeypatch):
        client = client_for("alice", "acme")
        monkeypatch.setattr(
            SimpleRateThrottle,
            "THROTTLE_RATES",
            {**SimpleRateThrottle.THROTTLE_RATES, "auth_user_failures": "3/min"},
        )
        codes = [self.change(client, current=f"guess{i}").status_code for i in range(4)]
        assert codes == [400, 400, 400, 429]

    def test_spaces_in_passwords_are_kept(self, alice, client_for, login):
        padded = "  " + NEW_PASSWORD + "  "
        assert self.change(client_for("alice", "acme"), new=padded).status_code == 200
        assert login("alice", password=padded)["access"]

    def test_works_without_a_tenant(self, db, api, login):
        get_user_model().objects.create_user("nina", "nina@example.com", PASSWORD)
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {login('nina')['access']}")
        response = self.change(api)
        assert response.status_code == 200
        assert response.json()["tenant"] is None


@pytest.mark.django_db
class TestChangeEmail:
    def ask(self, client, email="alice@new.example.com", password=PASSWORD):
        return client.post(EMAIL_URL, {"email": email, "password": password}, format="json")

    def test_change_happens_only_after_the_new_address_confirms(
        self, alice, api, client_for, commit, mailoutbox
    ):
        with commit():
            assert self.ask(client_for("alice", "acme")).status_code == 202
        notice, to_new = mailoutbox  # The notice goes out first.
        assert notice.to == ["alice@example.com"]
        assert to_new.to == ["alice@new.example.com"]
        assert "alice@new.example.com" in notice.body
        alice.refresh_from_db()
        assert alice.email == "alice@example.com"  # Not yet.

        response = api.post(CONFIRM_URL, {"token": token_in(to_new)}, format="json")
        assert response.status_code == 204
        alice.refresh_from_db()
        assert alice.email == "alice@new.example.com"
        assert is_verified(alice)

    def test_link_is_useless_once_the_address_changed_again(
        self, alice, api, client_for, commit, mailoutbox
    ):
        with commit():
            self.ask(client_for("alice", "acme"))
        alice.email = "elsewhere@example.com"
        alice.save()
        token = token_in(link_to(mailoutbox, "alice@new.example.com"))
        response = api.post(CONFIRM_URL, {"token": token}, format="json")
        assert response.status_code == 400

    def test_changing_the_password_kills_a_pending_link(
        self, alice, api, client_for, commit, mailoutbox
    ):
        # The notice tells the owner to change the password if it wasn't them;
        # that must stop the change.
        with commit():
            self.ask(client_for("alice", "acme"))
        alice.set_password(NEW_PASSWORD)
        alice.save()
        token = token_in(link_to(mailoutbox, "alice@new.example.com"))
        assert api.post(CONFIRM_URL, {"token": token}, format="json").status_code == 400
        alice.refresh_from_db()
        assert alice.email == "alice@example.com"

    def test_an_address_another_account_uses_is_refused(self, alice, bob, client_for):
        response = self.ask(client_for("alice", "acme"), email="BOB@example.com")
        assert response.status_code == 400
        assert "email" in response.json()

    def test_address_taken_meanwhile_is_refused_at_confirmation(
        self, alice, api, client_for, commit, mailoutbox
    ):
        with commit():
            self.ask(client_for("alice", "acme"))
        get_user_model().objects.create_user("late", "alice@new.example.com", PASSWORD)
        token = token_in(link_to(mailoutbox, "alice@new.example.com"))
        assert api.post(CONFIRM_URL, {"token": token}, format="json").status_code == 400

    def test_long_addresses_fit_in_the_link(self, db, globex, api, login, commit, mailoutbox):
        old, new = "o" * 150 + "@example.com", "n" * 150 + "@example.com"
        user = get_user_model().objects.create_user("longmail", old, PASSWORD)
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {login('longmail')['access']}")
        with commit():
            assert self.ask(api, email=new).status_code == 202
        token = token_in(link_to(mailoutbox, new))
        assert len(token) > 512
        assert api.post(CONFIRM_URL, {"token": token}, format="json").status_code == 204
        user.refresh_from_db()
        assert user.email == new

    def test_needs_the_password(self, alice, client_for, mailoutbox):
        response = self.ask(client_for("alice", "acme"), password="wrong")
        assert response.status_code == 400
        assert mailoutbox == []

    def test_same_address_is_refused(self, alice, client_for):
        response = self.ask(client_for("alice", "acme"), email="ALICE@example.com")
        assert response.status_code == 400

    def test_one_request_a_minute(self, alice, client_for, commit, mailoutbox):
        client = client_for("alice", "acme")
        with commit():
            assert self.ask(client).status_code == 202
            assert self.ask(client, email="other@example.com").status_code == 429
        assert len(mailoutbox) == 2  # One link, one notice.

    @pytest.mark.parametrize("token", ["nonsense", ""])
    def test_bad_token_is_refused(self, db, api, token):
        assert api.post(CONFIRM_URL, {"token": token}, format="json").status_code == 400

    def test_confirming_claims_invitations_to_the_new_address(
        self, alice, bob, api, client_for, commit, mailoutbox
    ):
        # bob (globex) invites an address nobody has confirmed yet...
        client_for("bob", "globex").post(
            "/api/invitations/", {"user": "alice@new.example.com"}, format="json"
        )
        # ...then alice moves her account to it. Alice is already in globex,
        # so use acme's view of her own invitations: none to globex appear,
        # but the row is now hers.
        with commit():
            self.ask(client_for("alice", "acme"))
        token = token_in(link_to(mailoutbox, "alice@new.example.com"))
        api.post(CONFIRM_URL, {"token": token}, format="json")
        from tenancy.models import Invitation

        invitation = Invitation.all_tenants.get(identifier="alice@new.example.com")
        assert invitation.invitee_id == alice.pk
