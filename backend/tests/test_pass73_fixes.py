"""Fixes from the 73rd bug-hunt pass (backend)."""

from datetime import timedelta

import pytest
from django.core import mail
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from accounts import emails
from tenancy import members
from tenancy.lifecycle import blocking_tenants
from tenancy.models import Membership, Tenant
from tenancy.tasks import onboard_stragglers, send_invitation_email

from .conftest import _user
from .test_invitations import dave, invite  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db
Role = Membership.Role


@pytest.fixture
def bob(acme):
    """A second owner, deactivated by an operator."""
    user = _user("bob", a=(acme, Role.OWNER))
    user.is_active = False
    user.save(update_fields=["is_active"])
    return user


def test_a_deactivated_owner_doesnt_count_as_another_owner(alice, bob, acme):
    _user("erin", a=(acme, Role.MEMBER))
    mine = Membership.objects.get(user=alice, tenant=acme)
    with pytest.raises(ValidationError):
        members.change_role(mine, mine, Role.MEMBER)
    assert blocking_tenants(alice) == [acme]


def test_delete_on_end_other_sessions_is_405(alice, client_for):
    response = client_for("alice", "acme").delete("/api/auth/sessions/end-others/")
    assert response.status_code == 405


def test_tenants_whose_onboarding_was_lost_are_queued_again(
    acme, settings, django_capture_on_commit_callbacks
):
    settings.CELERY_TASK_ALWAYS_EAGER = True
    stuck = Tenant.objects.create(slug="stuck", name="Stuck")
    Tenant.objects.filter(pk=stuck.pk).update(
        onboarded_at=None, created_at=timezone.now() - timedelta(hours=1)
    )
    fresh = Tenant.objects.create(slug="fresh", name="Fresh")  # Its own task may yet run.
    Tenant.objects.filter(pk=fresh.pk).update(onboarded_at=None)
    with django_capture_on_commit_callbacks(execute=True):
        assert onboard_stragglers() == 1
    stuck.refresh_from_db()
    assert stuck.onboarded_at is not None


def test_a_failed_invitation_mail_gives_its_cooldown_back(
    alice,
    dave,  # noqa: F811
    acme,
    client_for,
    monkeypatch,
):
    from tenancy.models import Invitation

    invite(client_for("alice", "acme"), "dave")
    invitation = Invitation.all_tenants.get(tenant=acme, invitee=dave)
    real = emails.send_template_mail
    mail.outbox.clear()
    from django.core.cache import cache

    cache.clear()

    def down(*args, **kwargs):
        raise ConnectionError("SMTP timed out")

    monkeypatch.setattr(emails, "send_template_mail", down)
    with pytest.raises(ConnectionError):
        send_invitation_email(invitation.pk)
    monkeypatch.setattr(emails, "send_template_mail", real)
    assert send_invitation_email(invitation.pk) is True  # "Send again" goes.
    assert len(mail.outbox) == 1
