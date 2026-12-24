"""Plans: limits on members, projects and webhooks, usage, and changing plans."""

from io import StringIO

import pytest
from django.contrib.auth import get_user_model
from django.core import checks
from django.core.management import CommandError, call_command

from audit.models import AuditEvent
from tenancy import plans
from tenancy.models import Invitation, Membership, Tenant
from tenancy.signals import plan_changed

from .conftest import PASSWORD

PLANS = {
    "tiny": {"label": "Tiny", "limits": {"members": 2, "projects": 1, "webhooks": 0}},
    "big": {"label": "Big", "limits": {"members": 10, "projects": 10}},
}


@pytest.fixture(autouse=True)
def tiny_plans(settings):
    settings.PLANS = PLANS
    settings.DEFAULT_PLAN = "tiny"


@pytest.fixture
def owner(alice, acme, client_for):
    acme.plan = "tiny"
    acme.save()
    return client_for("alice", "acme")


def signed_in(login, name):
    """A client signed in without a tenant."""
    from rest_framework.test import APIClient

    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {login(name)['access']}")
    return client


def make_user(name):
    return get_user_model().objects.create_user(
        username=name, email=f"{name}@example.com", password=PASSWORD
    )


@pytest.mark.django_db
class TestLimits:
    def test_new_tenants_start_on_the_default_plan(self):
        assert Tenant.objects.create(slug="newco", name="New").plan == "tiny"

    def test_projects(self, owner):
        assert owner.post("/api/projects/", {"name": "One"}, format="json").status_code == 201
        response = owner.post("/api/projects/", {"name": "Two"}, format="json")
        assert response.status_code == 403
        body = response.json()
        assert body["code"] == "plan_limit" and body["resource"] == "projects"
        assert body["limit"] == 1 and "Tiny plan allows 1 projects" in body["detail"]

    def test_invitations_take_seats(self, owner):
        make_user("dave"), make_user("erin")
        # alice is one member; the plan has two seats.
        assert owner.post("/api/invitations/", {"user": "dave"}, format="json").status_code == 201
        response = owner.post("/api/invitations/", {"user": "erin"}, format="json")
        assert response.status_code == 403 and response.json()["resource"] == "members"
        # Re-inviting the same person replaces the invitation, taking no new seat.
        again = owner.post("/api/invitations/", {"user": "dave", "role": "admin"}, format="json")
        assert again.status_code == 201

    def test_reinviting_after_expiry_takes_a_seat(self, owner):
        from datetime import timedelta

        from django.utils import timezone

        make_user("dave"), make_user("erin")
        owner.post("/api/invitations/", {"user": "dave"}, format="json")
        Invitation.all_tenants.update(expires_at=timezone.now() - timedelta(days=1))
        assert owner.post("/api/invitations/", {"user": "erin"}, format="json").status_code == 201
        response = owner.post("/api/invitations/", {"user": "dave"}, format="json")
        assert response.status_code == 403 and response.json()["resource"] == "members"

    def test_expired_invitations_free_their_seat(self, owner, acme):
        make_user("dave"), make_user("erin")
        owner.post("/api/invitations/", {"user": "dave"}, format="json")
        from django.utils import timezone

        Invitation.all_tenants.update(expires_at=timezone.now())
        assert owner.post("/api/invitations/", {"user": "erin"}, format="json").status_code == 201

    def test_a_declined_invitation_holds_its_seat_until_it_expires(self, owner, acme):
        # It still shows as pending, so freeing its seat would tell the tenant that
        # this person exists and said no.
        make_user("dave"), make_user("erin")
        owner.post("/api/invitations/", {"user": "dave"}, format="json")
        from django.utils import timezone

        Invitation.all_tenants.update(declined_at=timezone.now())
        response = owner.post("/api/invitations/", {"user": "erin"}, format="json")
        assert response.status_code == 403 and response.json()["code"] == "plan_limit"
        # Sending it again replaces it, in the seat it already holds, exactly as for
        # one still pending.
        assert owner.post("/api/invitations/", {"user": "dave"}, format="json").status_code == 201

    def test_accepting_after_the_plan_shrank(self, owner, acme, login):
        make_user("dave")
        owner.post("/api/invitations/", {"user": "dave"}, format="json")
        invitation = Invitation.all_tenants.get()
        Membership.objects.create(user=make_user("erin"), tenant=acme, role="member")
        dave = signed_in(login, "dave")
        response = dave.post(f"/api/me/invitations/{invitation.pk}/accept/")
        assert response.status_code == 403 and response.json()["code"] == "plan_limit"
        assert Invitation.all_tenants.filter(pk=invitation.pk).exists()  # Still there.
        plans.change_plan(acme, "big")
        assert dave.post(f"/api/me/invitations/{invitation.pk}/accept/").status_code == 200

    def test_webhooks(self, owner):
        response = owner.post("/api/webhooks/", {"url": "https://x.example.com/"}, format="json")
        assert response.status_code == 403 and response.json()["resource"] == "webhooks"

    def test_missing_limits_are_unlimited(self, owner, acme):
        plans.change_plan(acme, "big")
        assert plans.limit(acme, "webhooks") is None
        response = owner.post("/api/webhooks/", {"url": "https://x.example.com/"}, format="json")
        assert response.status_code == 201

    def test_an_unknown_plan_falls_back_to_the_default(self, acme):
        Tenant.objects.filter(pk=acme.pk).update(plan="gone")
        acme.refresh_from_db()
        assert plans.limit(acme, "projects") == 1


@pytest.mark.django_db
class TestUsage:
    def test_members_see_the_plan_and_usage(self, owner, alice, bob, acme, client_for):
        Membership.objects.create(user=bob, tenant=acme, role="member")
        owner.post("/api/projects/", {"name": "One"}, format="json")
        body = client_for("bob", "acme").get("/api/tenant/plan/").json()
        assert body == {
            "plan": "tiny",
            "label": "Tiny",
            "usage": {
                "members": {"used": 2, "limit": 2},
                "projects": {"used": 1, "limit": 1},
                "webhooks": {"used": 0, "limit": 0},
            },
        }

    def test_needs_a_tenant(self, db, login):
        make_user("zed")  # Belongs to no tenant.
        assert signed_in(login, "zed").get("/api/tenant/plan/").status_code in (401, 403)

    def test_in_the_export(self, owner):
        import json

        response = owner.get("/api/tenant/export/")
        content = b"".join(response.streaming_content) if response.streaming else response.content
        assert json.loads(content)["tenant"]["plan"] == "tiny"


@pytest.mark.django_db
class TestChangingPlans:
    def test_change_plan_audits_and_signals(self, acme, alice):
        seen = []

        def receiver(sender, tenant, old, new, **kwargs):
            seen.append((tenant.slug, old, new))

        plan_changed.connect(receiver)
        try:
            assert plans.change_plan(acme, "big", actor=alice)
            assert not plans.change_plan(acme, "big")
        finally:
            plan_changed.disconnect(receiver)
        assert seen == [("acme", "tiny", "big")]
        event = AuditEvent.all_tenants.get(tenant=acme, action="tenant.plan_changed")
        assert event.data == {"from": "tiny", "to": "big"} and event.actor == alice

    def test_unknown_plans_are_refused(self, acme):
        with pytest.raises(ValueError, match="Unknown plan"):
            plans.change_plan(acme, "nope")

    def test_command(self, acme, alice, client_for):
        out = StringIO()
        call_command("set_plan", "acme", "big", stdout=out)
        assert "acme is now on Big." in out.getvalue()
        call_command("set_plan", "acme", "big", stdout=out)
        assert "already on Big" in out.getvalue()
        session = client_for("alice", "acme")
        for name in ("A", "B"):
            session.post("/api/projects/", {"name": name}, format="json")
        out = StringIO()
        call_command("set_plan", "acme", "tiny", stdout=out)
        assert "Over the limit: 2 projects of 1" in out.getvalue()
        with pytest.raises(CommandError, match="No tenant"):
            call_command("set_plan", "nope", "big")

    def test_admin_change_goes_through_change_plan(self, acme, admin_client):
        from django.urls import reverse

        url = reverse("admin:tenancy_tenant_change", args=[acme.pk])
        page = admin_client.get(url)
        assert page.status_code == 200 and b'value="big"' in page.content
        form = page.context["adminform"].form
        data = {k: v for k, v in form.initial.items() if v is not None}
        data.update(
            {
                "slug": "acme",
                "name": "Acme",
                "is_active": "on",
                "plan": "big",
                "theme-TOTAL_FORMS": "0",
                "theme-INITIAL_FORMS": "0",
                "memberships-TOTAL_FORMS": "0",
                "memberships-INITIAL_FORMS": "0",
            }
        )
        response = admin_client.post(url, data)
        assert response.status_code == 302, response.context["adminform"].form.errors
        acme.refresh_from_db()
        assert acme.plan == "big"
        assert AuditEvent.all_tenants.filter(action="tenant.plan_changed").count() == 1


# Django 6's model checks ask the database what it supports (JSON fields).
@pytest.mark.django_db
def test_checks_warn_about_the_old_webhook_setting(monkeypatch):
    monkeypatch.setenv("WEBHOOKS_PER_TENANT", "10")
    assert "tenancy.W010" in {e.id for e in checks.run_checks()}


# Django 6's model checks ask the database what it supports (JSON fields).
@pytest.mark.django_db
def test_checks_catch_bad_plan_settings(settings):
    settings.DEFAULT_PLAN = "nope"
    settings.PLANS = {"x": {"limits": {"seats": 3}}}
    ids = {e.id for e in checks.run_checks()}
    assert {"tenancy.E010", "tenancy.E011"} <= ids
