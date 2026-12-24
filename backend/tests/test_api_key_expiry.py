"""A heads-up before an API key expires: in Notifications and by email, once."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apikeys.models import ApiKey
from apikeys.tasks import send_expiry_warning_email, warn_expiring_api_keys
from notifications.models import Notification

from .test_api_keys import KEYS, make_key

INBOX = "/api/me/notifications/"


@pytest.fixture
def session(alice, client_for):
    return client_for("alice", "acme")


@pytest.fixture
def verified(alice):
    from accounts.emails import mark_verified

    mark_verified(alice)
    return alice


@pytest.fixture
def warn(django_capture_on_commit_callbacks):
    def run():
        with django_capture_on_commit_callbacks(execute=True):
            return warn_expiring_api_keys()

    return run


def key_expiring_in(session, days: float, name="CI deploy"):
    body = make_key(session, name=name, expires_in_days=30)
    ApiKey.all_tenants.filter(pk=body["id"]).update(
        expires_at=timezone.now() + timedelta(days=days)
    )
    return body


def inbox(session):
    return [n for n in session.get(INBOX).json()["results"] if n["kind"] == "api_key_expiring"]


@pytest.mark.django_db
class TestWarning:
    def test_warns_in_the_inbox_and_by_mail(self, warn, session, verified, mailoutbox):
        body = key_expiring_in(session, 3)
        key_expiring_in(session, 20, name="Later")
        assert warn() == 1
        (line,) = inbox(session)
        assert line["tenant"]["slug"] == "acme"
        assert line["data"]["name"] == "CI deploy"
        stored = ApiKey.all_tenants.get(pk=body["id"])
        assert line["data"]["expires_at"] == stored.expires_at.isoformat()
        (mail,) = mailoutbox
        assert mail.to == ["alice@example.com"]
        assert mail.subject == 'Your tenantkit API key "CI deploy" expires soon'
        assert f"tk_{body['prefix']}" in mail.body and "in Acme" in mail.body
        assert "/api-keys?tenant=acme" in mail.body
        assert "Later" not in mail.body

    def test_once_per_key(self, warn, session, verified, mailoutbox):
        key_expiring_in(session, 3)
        assert warn() == 1
        assert warn() == 0
        assert len(mailoutbox) == 1
        assert len(inbox(session)) == 1

    def test_not_for_keys_already_expired_or_without_expiry(self, warn, session, verified):
        key_expiring_in(session, -1, name="Gone")
        make_key(session, name="Forever")
        assert warn() == 0
        assert inbox(session) == []

    def test_not_in_a_closed_tenant(self, warn, session, verified, acme):
        key_expiring_in(session, 3)
        acme.is_active = False
        acme.save(update_fields=["is_active"])
        assert warn() == 0

    def test_the_line_still_comes_without_a_confirmed_address(self, warn, session, mailoutbox):
        key_expiring_in(session, 3)
        assert warn() == 1
        assert len(inbox(session)) == 1
        assert mailoutbox == []

    def test_revoking_the_key_takes_the_line_away(self, warn, session, verified):
        body = key_expiring_in(session, 3)
        warn()
        assert session.delete(f"{KEYS}{body['id']}/").status_code == 204
        assert inbox(session) == []
        assert not Notification.objects.filter(kind="api_key_expiring").exists()

    def test_the_mail_is_checked_again_when_it_goes(self, session, verified, mailoutbox):
        body = key_expiring_in(session, 3)
        ApiKey.all_tenants.filter(pk=body["id"]).update(
            expires_at=timezone.now() - timedelta(minutes=1)
        )
        assert send_expiry_warning_email(body["id"]) is False
        assert send_expiry_warning_email(10**9) is False
        assert mailoutbox == []

    def test_a_failed_mail_is_retried(self, session, verified, monkeypatch):
        body = key_expiring_in(session, 3)
        import accounts.emails

        def down(*args, **kwargs):
            raise ConnectionRefusedError("mail server down")

        monkeypatch.setattr(accounts.emails, "send_template_mail", down)
        retried = []

        def retry(**kwargs):
            retried.append(kwargs["exc"])
            return RuntimeError("retrying")

        monkeypatch.setattr(send_expiry_warning_email, "retry", retry)
        with pytest.raises(RuntimeError, match="retrying"):
            send_expiry_warning_email(body["id"])
        assert isinstance(retried[0], ConnectionRefusedError)

    def test_one_bad_key_does_not_stop_the_rest(
        self, warn, session, verified, mailoutbox, monkeypatch
    ):
        first = key_expiring_in(session, 2, name="First")
        key_expiring_in(session, 3, name="Second")
        import notifications.services

        real = notifications.services.notify

        def flaky(users, kind, **kwargs):
            if kwargs["api_key"].pk == first["id"]:
                raise RuntimeError("boom")
            return real(users, kind, **kwargs)

        monkeypatch.setattr(notifications.services, "notify", flaky)
        assert warn() == 1
        assert [m.subject for m in mailoutbox] == ['Your tenantkit API key "Second" expires soon']
        # Not marked, so the next run tries it again.
        assert ApiKey.all_tenants.get(pk=first["id"]).expiry_warned_at is None
        monkeypatch.setattr(notifications.services, "notify", real)
        assert warn() == 1
