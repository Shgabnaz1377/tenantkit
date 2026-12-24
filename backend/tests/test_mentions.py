"""@mentions in comments mail the people they name."""

from urllib.parse import parse_qs, urlsplit

import pytest

from accounts.emails import UNSUBSCRIBE_SALT, mark_verified
from projects.mentions import names_in
from tenancy.models import Membership

from .conftest import _user

PROJECTS = "/api/projects/"
PREFS = "/api/auth/preferences/"


@pytest.mark.parametrize(
    ("body", "names"),
    [
        ("@dave look", {"dave"}),
        ("thanks @Dave.", {"dave"}),
        ("cc @dave, @erin-x and @f.g", {"dave", "erin-x", "f.g"}),
        ("mail me at alice@example.com", set()),
        ("@@dave", set()),
        ("just @", set()),
        ("(@dave)", {"dave"}),
    ],
)
def test_names_in(body, names):
    assert names_in(body) == names


@pytest.fixture
def commit(django_capture_on_commit_callbacks):
    return lambda: django_capture_on_commit_callbacks(execute=True)


@pytest.fixture
def dave(acme):
    user = _user("dave", a=(acme, Membership.Role.MEMBER))
    mark_verified(user)
    return user


@pytest.fixture
def owner(alice, client_for):
    mark_verified(alice)
    return client_for("alice", "acme")


@pytest.fixture
def project(owner):
    return owner.post(PROJECTS, {"name": "Apollo"}, format="json").json()["id"]


def say(session, project, body, commit):
    with commit():
        response = session.post(f"{PROJECTS}{project}/comments/", {"body": body}, format="json")
    assert response.status_code == 201, response.content
    return response.json()


@pytest.mark.django_db
class TestMentionMail:
    def test_mails_the_member_named(self, owner, dave, project, commit, mailoutbox):
        say(owner, project, "Can you check this, @dave?", commit)
        (message,) = mailoutbox
        assert message.to == ["dave@example.com"]
        assert message.subject == "alice mentioned you on Apollo"
        assert "Can you check this, @dave?" in message.body
        link = next(w for w in message.body.split() if w.startswith("http"))
        assert urlsplit(link).path == "/projects"
        assert parse_qs(urlsplit(link).query) == {"tenant": ["acme"], "comments": [str(project)]}

    def test_not_the_author_nor_strangers(self, owner, project, commit, mailoutbox, bob):
        mark_verified(bob)  # bob exists, but isn't in acme.
        say(owner, project, "@alice @bob @nobody", commit)
        assert mailoutbox == []

    def test_not_to_an_unconfirmed_address(self, owner, acme, project, commit, mailoutbox):
        _user("erin", a=(acme, Membership.Role.MEMBER))
        say(owner, project, "@erin", commit)
        assert mailoutbox == []

    def test_not_when_turned_off(self, owner, dave, project, commit, mailoutbox, client_for):
        session = client_for("dave", "acme")
        assert session.get(PREFS).json() == {"mentions": True, "due_reminders": True}
        assert session.patch(PREFS, {"mentions": False}, format="json").json() == {
            "mentions": False,
            "due_reminders": True,
        }
        say(owner, project, "@dave", commit)
        assert mailoutbox == []

    def test_once_per_project_every_ten_minutes(self, owner, dave, project, commit, mailoutbox):
        say(owner, project, "@dave one", commit)
        say(owner, project, "@dave two", commit)
        assert len(mailoutbox) == 1

    def test_an_edit_mails_only_the_newly_mentioned(
        self, owner, dave, acme, project, commit, mailoutbox
    ):
        erin = _user("erin", a=(acme, Membership.Role.MEMBER))
        mark_verified(erin)
        comment = say(owner, project, "@dave look", commit)
        mailoutbox.clear()
        with commit():
            owner.patch(
                f"{PROJECTS}{project}/comments/{comment['id']}/",
                {"body": "@dave and @erin look"},
                format="json",
            )
        assert [m.to for m in mailoutbox] == [["erin@example.com"]]

    def test_long_comments_are_cut_in_the_mail(self, owner, dave, project, commit, mailoutbox):
        say(owner, project, "@dave " + "x" * 900, commit)
        assert "x" * 500 not in mailoutbox[0].body
        assert "…" in mailoutbox[0].body

    def test_nothing_if_the_comment_is_gone_by_then(self, owner, dave, project, mailoutbox):
        from projects.models import Comment
        from projects.tasks import send_mention_emails

        assert send_mention_emails(12345, [dave.pk]) == 0
        comment = say(owner, project, "no mention", lambda: _nothing())
        Comment.all_tenants.filter(pk=comment["id"]).delete()
        assert send_mention_emails(comment["id"], [dave.pk]) == 0

    def test_nothing_if_they_left(self, owner, dave, project, commit, mailoutbox):
        from projects.tasks import send_mention_emails

        comment = say(owner, project, "hello", commit)
        Membership.objects.filter(user=dave).delete()
        assert send_mention_emails(comment["id"], [dave.pk]) == 0


@pytest.mark.django_db
class TestAtSendTime:
    def test_someone_edited_out_since_gets_nothing(self, owner, dave, acme, project, mailoutbox):
        from projects.models import Comment
        from projects.tasks import send_mention_emails

        comment = say(owner, project, "@dave look", lambda: _nothing())  # Not sent yet.
        Comment.all_tenants.filter(pk=comment["id"]).update(body="never mind")
        assert send_mention_emails(comment["id"], [dave.pk]) == 0
        assert mailoutbox == []

    def test_one_failure_spares_the_others_and_gives_back_the_cooldown(
        self, owner, dave, acme, project, mailoutbox, monkeypatch
    ):
        from accounts import emails
        from projects.tasks import send_mention_emails

        erin = _user("erin", a=(acme, Membership.Role.MEMBER))
        mark_verified(erin)
        comment = say(owner, project, "@dave @erin", lambda: _nothing())
        real = emails.send_template_mail

        def flaky(to, template, context, **kwargs):
            if to == "dave@example.com":
                raise OSError("mail server said no")
            return real(to, template, context, **kwargs)

        monkeypatch.setattr(emails, "send_template_mail", flaky)
        assert send_mention_emails(comment["id"], [dave.pk, erin.pk]) == 1
        assert [m.to for m in mailoutbox] == [["erin@example.com"]]
        monkeypatch.setattr(emails, "send_template_mail", real)
        assert send_mention_emails(comment["id"], [dave.pk]) == 1  # Not held back.


def _nothing():
    from contextlib import nullcontext

    return nullcontext()


@pytest.mark.django_db
class TestPreferences:
    def test_need_a_session_not_a_key(self, api):
        assert api.get(PREFS).status_code == 401

    def test_work_without_a_tenant(self, db, api, login):
        from django.contrib.auth import get_user_model

        from .conftest import PASSWORD

        get_user_model().objects.create_user("zed", "zed@example.com", PASSWORD)
        access = login("zed")["access"]
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
        assert api.patch(PREFS, {"mentions": False}, format="json").status_code == 200
        assert api.get(PREFS).json() == {"mentions": False, "due_reminders": True}

    def test_are_in_the_account_export(self, dave, client_for):
        session = client_for("dave", "acme")
        session.patch(PREFS, {"mentions": False}, format="json")
        export = session.get("/api/auth/account/export/").json()
        assert export["email_verification"]["mail_on_mentions"] is False


UNSUBSCRIBE = "/api/auth/unsubscribe/"


@pytest.mark.django_db
class TestUnsubscribe:
    @pytest.fixture
    def mail(self, owner, dave, project, commit, mailoutbox):
        say(owner, project, "@dave look", commit)
        (message,) = mailoutbox
        return message

    def test_the_mail_has_a_link_and_one_click_headers(self, mail):
        page = next(w for w in mail.body.split() if "/unsubscribe?" in w)
        assert urlsplit(page).path == "/unsubscribe"
        header = mail.extra_headers["List-Unsubscribe"]
        assert header.startswith("<") and header.endswith(">")
        one_click = urlsplit(header[1:-1])
        assert one_click.path == UNSUBSCRIBE
        assert parse_qs(one_click.query)["token"] == parse_qs(urlsplit(page).query)["token"]
        assert mail.extra_headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"

    def test_the_page_turns_mentions_off_without_signing_in(self, mail, api, dave, client_for):
        page = next(w for w in mail.body.split() if "/unsubscribe?" in w)
        token = parse_qs(urlsplit(page).query)["token"][0]
        response = api.post(UNSUBSCRIBE, {"token": token}, format="json")
        assert response.status_code == 200
        assert response.json() == {"kind": "mentions"}
        assert client_for("dave", "acme").get(PREFS).json()["mentions"] is False

    def test_a_mail_apps_one_click_post(self, mail, api, dave, client_for):
        url = mail.extra_headers["List-Unsubscribe"][1:-1]
        one_click = urlsplit(url)
        response = api.post(
            f"{one_click.path}?{one_click.query}",
            "List-Unsubscribe=One-Click",
            content_type="application/x-www-form-urlencoded",
        )
        assert response.status_code == 200
        assert client_for("dave", "acme").get(PREFS).json()["mentions"] is False

    def test_a_multipart_one_click_post(self, mail, api, dave, client_for):
        # RFC 8058 allows multipart/form-data, and its own example uses it.
        url = urlsplit(mail.extra_headers["List-Unsubscribe"][1:-1])
        response = api.post(
            f"{url.path}?{url.query}", {"List-Unsubscribe": "One-Click"}, format="multipart"
        )
        assert response.status_code == 200
        assert client_for("dave", "acme").get(PREFS).json()["mentions"] is False

    def test_then_no_more_mentions(self, mail, api, owner, project, commit, mailoutbox):
        url = urlsplit(mail.extra_headers["List-Unsubscribe"][1:-1])
        api.post(f"{url.path}?{url.query}", {}, format="json")
        mailoutbox.clear()
        from django.core.cache import cache

        cache.clear()  # Past the ten-minute cooldown.
        say(owner, project, "@dave again", commit)
        assert mailoutbox == []

    def test_a_get_does_nothing(self, mail, api, dave, client_for):
        url = urlsplit(mail.extra_headers["List-Unsubscribe"][1:-1])
        assert api.get(f"{url.path}?{url.query}").status_code == 405
        assert client_for("dave", "acme").get(PREFS).json()["mentions"] is True

    @pytest.mark.parametrize("token", ["", "nonsense", None])
    def test_a_bad_link_is_400(self, db, api, token):
        body = {} if token is None else {"token": token}
        response = api.post(UNSUBSCRIBE, body, format="json")
        assert response.status_code == 400
        assert "token" in response.json()

    def test_a_token_for_someone_gone_is_400(self, dave, api):
        from accounts.emails import unsubscribe_token

        token = unsubscribe_token(dave, "mentions")
        dave.delete()
        assert api.post(UNSUBSCRIBE, {"token": token}, format="json").status_code == 400

    def test_another_signed_value_is_not_a_token(self, dave, api):
        from django.core import signing

        forged = signing.dumps({"u": dave.pk, "k": "mentions"}, salt="something else")
        assert api.post(UNSUBSCRIBE, {"token": forged}, format="json").status_code == 400
        unknown = signing.dumps({"u": dave.pk, "k": "security"}, salt=UNSUBSCRIBE_SALT)
        assert api.post(UNSUBSCRIBE, {"token": unknown}, format="json").status_code == 400

    @pytest.mark.parametrize("body", ['"just-a-token"', '["token"]'])
    def test_a_body_that_is_not_an_object_is_400(self, db, api, body):
        response = api.post(UNSUBSCRIBE, body, content_type="application/json")
        assert response.status_code == 400

    def test_one_click_goes_to_the_api_host_when_it_has_its_own(
        self, owner, dave, project, commit, mailoutbox, settings
    ):
        settings.API_URL = "https://api.example.test"
        say(owner, project, "@dave look", commit)
        (message,) = mailoutbox
        url = message.extra_headers["List-Unsubscribe"][1:-1]
        assert url.startswith("https://api.example.test/api/auth/unsubscribe/?token=")
