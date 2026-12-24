"""Email verification, password reset and invitation emails."""

import re
from urllib.parse import parse_qs, urlsplit

import pytest
from django.contrib.auth import get_user_model

from accounts.emails import mark_verified, verification_token
from tenancy.models import Membership

from .conftest import PASSWORD

SIGNUP = "/api/auth/signup/"
VERIFY = "/api/auth/verify-email/"
RESEND = "/api/auth/verify-email/resend/"
RESET = "/api/auth/password-reset/"
CONFIRM = "/api/auth/password-reset/confirm/"
REFRESH = "/api/auth/refresh/"
NEW_PASSWORD = "a-much-better-passphrase-42"


@pytest.fixture
def commit(django_capture_on_commit_callbacks):
    """Run on_commit callbacks (the mail tasks), as a real commit would."""
    return lambda: django_capture_on_commit_callbacks(execute=True)


def link_params(message) -> dict:
    url = re.search(r"https?://\S+", message.body).group(0)
    return {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}


def signup(api, username="erin", email="erin@example.com"):
    body = {
        "username": username,
        "email": email,
        "password": PASSWORD + "-x9",
        "tenant_slug": f"{username}-co",
        "tenant_name": f"{username} Co",
    }
    return api.post(SIGNUP, body, format="json")


@pytest.mark.django_db
class TestVerification:
    def test_sign_up_sends_a_link_that_verifies(self, api, commit, mailoutbox):
        with commit():
            response = signup(api)
        assert response.json()["user"]["email_verified"] is False
        (message,) = mailoutbox
        assert message.to == ["erin@example.com"]
        assert "http://localhost:5173/verify-email?token=" in message.body

        token = link_params(message)["token"]
        assert api.post(VERIFY, {"token": token}, format="json").status_code == 204
        assert get_user_model().objects.get(username="erin").verified_email.email == (
            "erin@example.com"
        )
        # Using the link twice is harmless.
        assert api.post(VERIFY, {"token": token}, format="json").status_code == 204

    def test_session_and_me_report_verification(self, alice, login, client_for):
        assert login("alice")["user"]["email_verified"] is False
        mark_verified(alice)
        assert login("alice")["user"]["email_verified"] is True
        assert client_for("alice", "acme").get("/api/auth/me/").json()["user"]["email_verified"]

    @pytest.mark.parametrize("token", ["nonsense", ""])
    def test_bad_token_is_refused(self, db, api, token):
        assert api.post(VERIFY, {"token": token}, format="json").status_code == 400

    def test_link_for_an_old_address_stops_working(self, alice, api):
        token = verification_token(alice)
        alice.email = "alice@new.example.com"
        alice.save()
        response = api.post(VERIFY, {"token": token}, format="json")
        assert response.status_code == 400
        assert "expired" in response.json()["token"][0]

    def test_expired_link_is_refused(self, alice, api, settings):
        token = verification_token(alice)
        settings.EMAIL_VERIFICATION_MAX_AGE = -1
        assert api.post(VERIFY, {"token": token}, format="json").status_code == 400

    def test_resend_is_limited_to_one_a_minute(self, alice, client_for, commit, mailoutbox):
        client = client_for("alice", "acme")
        with commit():
            response = client.post(RESEND)
        assert response.json() == {"sent": True, "email_verified": False}
        assert client.post(RESEND).status_code == 429
        assert len(mailoutbox) == 1

    def test_resend_when_already_verified_sends_nothing(self, alice, client_for, mailoutbox):
        mark_verified(alice)
        response = client_for("alice", "acme").post(RESEND)
        assert response.json() == {"sent": False, "email_verified": True}
        assert mailoutbox == []

    def test_account_without_address_has_nothing_to_verify(self, db, api, login, mailoutbox):
        get_user_model().objects.create_user("noemail", password=PASSWORD)
        session = login("noemail")
        assert session["user"]["email_verified"] is None
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {session['access']}")
        assert api.post(RESEND).json() == {"sent": False, "email_verified": None}
        assert mailoutbox == []

    def test_resend_works_for_a_user_with_no_tenant(self, db, api, login, commit, mailoutbox):
        get_user_model().objects.create_user("nina", "nina@example.com", PASSWORD)
        access = login("nina")["access"]
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
        with commit():
            assert api.post(RESEND).json()["sent"] is True
        assert len(mailoutbox) == 1


@pytest.mark.django_db
class TestPasswordReset:
    @pytest.fixture(autouse=True)
    def _confirmed(self, request):
        """Reset links go only to confirmed addresses; alice's and bob's are, here."""
        for name in ("alice", "bob"):
            if name in request.fixturenames:
                mark_verified(request.getfixturevalue(name))

    def test_no_link_to_an_address_never_confirmed(self, db, api, commit, mailoutbox):
        from accounts.models import VerifiedEmail

        from .conftest import _user

        typo = _user("tom")
        typo.email = "tom@exmaple.com"  # Mistyped at sign-up; someone else's inbox.
        typo.save()
        VerifiedEmail.objects.filter(user=typo).delete()
        for identifier in ("tom", "tom@exmaple.com"):
            with commit():
                response = api.post(RESET, {"user": identifier}, format="json")
            assert response.status_code == 202  # The same answer as for anyone.
        assert mailoutbox == []

    @pytest.mark.parametrize("identifier", ["alice", "ALICE", "alice@example.com"])
    def test_request_sends_a_link(self, alice, api, commit, mailoutbox, identifier):
        with commit():
            response = api.post(RESET, {"user": identifier}, format="json")
        assert response.status_code == 202
        (message,) = mailoutbox
        assert message.to == ["alice@example.com"]
        assert "within 60 minutes" in message.body

    @pytest.mark.parametrize("identifier", ["nobody", "nobody@example.com"])
    def test_unknown_account_gets_the_same_answer(self, db, api, commit, mailoutbox, identifier):
        with commit():
            response = api.post(RESET, {"user": identifier}, format="json")
        assert response.status_code == 202
        assert mailoutbox == []

    def _link(self, api, commit, mailoutbox, user="alice") -> dict:
        with commit():
            api.post(RESET, {"user": user}, format="json")
        return link_params(mailoutbox[-1])

    def test_new_password_works_and_signs_out_everywhere(
        self, alice, api, login, commit, mailoutbox
    ):
        old_refresh = login("alice")["refresh"]
        params = self._link(api, commit, mailoutbox)
        response = api.post(CONFIRM, {**params, "password": NEW_PASSWORD}, format="json")
        assert response.status_code == 204
        assert login("alice", password=NEW_PASSWORD)["access"]
        assert api.post(REFRESH, {"refresh": old_refresh}, format="json").status_code == 401
        alice.refresh_from_db()
        assert alice.verified_email.email == "alice@example.com"  # The link was read there.

    def test_link_works_once(self, alice, api, commit, mailoutbox):
        params = self._link(api, commit, mailoutbox)
        api.post(CONFIRM, {**params, "password": NEW_PASSWORD}, format="json")
        again = api.post(CONFIRM, {**params, "password": NEW_PASSWORD + "!"}, format="json")
        assert again.status_code == 400

    def test_weak_password_is_refused_and_link_stays_valid(self, alice, api, commit, mailoutbox):
        params = self._link(api, commit, mailoutbox)
        weak = api.post(CONFIRM, {**params, "password": "123"}, format="json")
        assert weak.status_code == 400
        assert "password" in weak.json()
        ok = api.post(CONFIRM, {**params, "password": NEW_PASSWORD}, format="json")
        assert ok.status_code == 204

    @pytest.mark.parametrize("field", ["uid", "token"])
    def test_tampered_link_is_refused(self, alice, bob, api, commit, mailoutbox, field):
        params = self._link(api, commit, mailoutbox)
        bobs = self._link(api, commit, mailoutbox, user="bob")
        mixed = {**params, field: bobs[field]}
        response = api.post(CONFIRM, {**mixed, "password": NEW_PASSWORD}, format="json")
        assert response.status_code == 400

    def test_repeated_requests_send_one_mail_a_minute(self, alice, api, commit, mailoutbox):
        with commit():
            for _ in range(5):
                assert api.post(RESET, {"user": "alice"}, format="json").status_code == 202
        assert len(mailoutbox) == 1

    def test_known_and_unknown_accounts_take_the_same_path(self, alice, api, commit, monkeypatch):
        # The lookup happens in the task, so the request does the same work either way.
        from accounts.tasks import send_password_reset_email

        queued = []
        monkeypatch.setattr(send_password_reset_email, "delay", lambda *a: queued.append(a))
        with commit():
            api.post(RESET, {"user": "alice"}, format="json")
            api.post(RESET, {"user": "nobody"}, format="json")
        assert queued == [("alice",), ("nobody",)]

    def test_garbage_uid_is_refused(self, db, api):
        body = {"uid": "!!!", "token": "x", "password": NEW_PASSWORD}
        assert api.post(CONFIRM, body, format="json").status_code == 400


@pytest.mark.django_db
class TestInvitationEmail:
    @pytest.fixture
    def dave(self, globex):
        user = get_user_model().objects.create_user("dave", "dave@example.com", PASSWORD)
        Membership.objects.create(user=user, tenant=globex)
        return user

    def invite(self, client_for, who):
        return client_for("alice", "acme").post(
            "/api/invitations/", {"user": who, "role": "admin"}, format="json"
        )

    def test_verified_invitee_is_told(self, alice, dave, client_for, commit, mailoutbox):
        mark_verified(dave)
        with commit():
            assert self.invite(client_for, "dave@example.com").status_code == 201
        (message,) = mailoutbox
        assert message.to == ["dave@example.com"]
        assert message.subject == "Invitation to join Acme on tenantkit"
        assert "alice invited you to join Acme as admin." in message.body
        assert "http://localhost:5173/tenants" in message.body

    def test_unverified_or_unknown_invitee_gets_no_mail(
        self, alice, dave, client_for, commit, mailoutbox
    ):
        with commit():
            self.invite(client_for, "dave")  # Username matches, address unverified.
            self.invite(client_for, "stranger@example.com")
        assert mailoutbox == []


@pytest.mark.django_db
class TestMailFailures:
    """A mail that can't be queued or sent never turns a saved change into a 500."""

    @pytest.fixture
    def broker_down(self, monkeypatch):
        from accounts.tasks import send_password_reset_email, send_verification_email

        def fail(*args):
            raise ConnectionError("broker unreachable")

        for task in (send_verification_email, send_password_reset_email):
            monkeypatch.setattr(task, "delay", fail)

    @pytest.mark.usefixtures("broker_down")
    def test_sign_up_still_succeeds(self, api, commit):
        with commit():
            response = signup(api)
        assert response.status_code == 201
        assert response.json()["access"]

    @pytest.mark.usefixtures("broker_down")
    def test_reset_request_answers_the_same(self, alice, api, commit):
        with commit():
            known = api.post(RESET, {"user": "alice"}, format="json")
            unknown = api.post(RESET, {"user": "nobody"}, format="json")
        assert known.status_code == unknown.status_code == 202


@pytest.mark.django_db
class TestInvitationsAndConfirmation:
    @pytest.fixture
    def erin(self, globex):
        user = get_user_model().objects.create_user("erin", "erin@example.com", PASSWORD)
        Membership.objects.create(user=user, tenant=globex)
        return user

    def offers(self, client_for, username="erin"):
        return client_for(username, "globex").get("/api/me/invitations/").json()

    def test_confirming_an_address_claims_invitations_waiting_for_it(self, alice, erin, client_for):
        client_for("alice", "acme").post(
            "/api/invitations/", {"user": "erin@example.com"}, format="json"
        )
        assert self.offers(client_for) == []  # Not confirmed yet: not hers.
        mark_verified(erin)
        assert [o["tenant"] for o in self.offers(client_for)] == ["acme"]

    def test_a_second_account_confirming_the_address_takes_nothing(
        self, alice, erin, globex, client_for
    ):
        # Both accounts proved they read that inbox; the invitation stays with
        # the one it was matched to, and erin's later confirmation claims nothing.
        twin = get_user_model().objects.create_user("twin", "erin@example.com", PASSWORD)
        Membership.objects.create(user=twin, tenant=globex)
        mark_verified(twin)
        client_for("alice", "acme").post(
            "/api/invitations/", {"user": "erin@example.com"}, format="json"
        )
        mark_verified(erin)
        assert self.offers(client_for) == []
        assert len(self.offers(client_for, "twin")) == 1

    def test_old_match_to_an_unconfirmed_address_is_not_offered(
        self, alice, acme, erin, client_for
    ):
        # Matched before confirmation was required: the row names erin, but she
        # never proved the address is hers.
        from tenancy.context import tenant_context
        from tenancy.models import Invitation

        with tenant_context(acme):
            Invitation.objects.create(identifier="erin@example.com", invitee=erin, invited_by=alice)
        assert self.offers(client_for) == []
        mark_verified(erin)
        assert len(self.offers(client_for)) == 1

    def test_re_inviting_sends_one_notice_an_hour(
        self, alice, erin, client_for, commit, mailoutbox
    ):
        mark_verified(erin)
        client = client_for("alice", "acme")
        with commit():
            for role in ("member", "admin", "member"):
                client.post("/api/invitations/", {"user": "erin", "role": role}, format="json")
        assert len(mailoutbox) == 1
