"""Invite links: making them, joining through them, and their limits."""

from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework.throttling import SimpleRateThrottle

from accounts.models import VerifiedEmail
from audit.models import AuditEvent
from tenancy.models import Invitation, InviteLink, Membership

from .conftest import PASSWORD

LINKS = "/api/invite-links/"


def token_of(body):
    return parse_qs(urlsplit(body["url"]).query)["token"][0]


def make_link(session, **body):
    response = session.post(LINKS, body, format="json")
    assert response.status_code == 201, response.content
    return response.json()


def signed_in(login, name):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {login(name)['access']}")
    return client


def newcomer(name="nina", email=None, verified=False):
    user = get_user_model().objects.create_user(
        username=name, email=email or f"{name}@example.com", password=PASSWORD
    )
    if verified:
        VerifiedEmail.objects.create(user=user, email=user.email)
    return user


@pytest.fixture
def owner(alice, client_for):
    return client_for("alice", "acme")


@pytest.mark.django_db
class TestMaking:
    def test_link_is_shown_once_and_only_hashed(self, owner, acme, settings):
        settings.APP_URL = "https://app.example.com"
        body = make_link(owner, max_uses=3)
        assert body["url"].startswith("https://app.example.com/join?token=")
        token = token_of(body)
        stored = InviteLink.all_tenants.get(pk=body["id"])
        assert token not in stored.token_hash
        listed = owner.get(LINKS).json()
        assert listed[0]["max_uses"] == 3 and listed[0]["usable"] is True
        assert "url" not in listed[0]
        event = AuditEvent.all_tenants.get(tenant=acme, action="invite_link.created")
        assert event.data["max_uses"] == 3 and event.data["role"] == "member"

    def test_members_cannot_make_or_see_links(self, owner, bob, acme, client_for):
        Membership.objects.create(user=bob, tenant=acme, role="member")
        member = client_for("bob", "acme")
        assert member.get(LINKS).status_code == 403
        assert member.post(LINKS, {}, format="json").status_code == 403

    def test_only_owners_hand_out_admin(self, owner, bob, acme, client_for):
        Membership.objects.create(user=bob, tenant=acme, role="admin")
        admin = client_for("bob", "acme")
        assert admin.post(LINKS, {"role": "admin"}, format="json").status_code == 403
        admin_link = make_link(owner, role="admin")
        assert admin.delete(f"{LINKS}{admin_link['id']}/").status_code == 403
        assert owner.post(LINKS, {"role": "owner"}, format="json").status_code == 400

    @pytest.mark.parametrize(
        "body",
        [
            {"expires_in_days": 0},
            {"expires_in_days": 91},
            {"max_uses": 0},
            {"allowed_domain": "not a domain"},
            {"allowed_domain": "localhost"},
        ],
    )
    def test_bad_input(self, owner, body):
        assert owner.post(LINKS, body, format="json").status_code == 400

    def test_revoke(self, owner, acme, login):
        body = make_link(owner)
        assert owner.delete(f"{LINKS}{body['id']}/").status_code == 204
        newcomer()
        assert signed_in(login, "nina").post(f"/api/join/{token_of(body)}/").status_code == 404
        assert AuditEvent.all_tenants.filter(action="invite_link.revoked").exists()


@pytest.mark.django_db
class TestJoining:
    def test_preview_needs_no_sign_in(self, owner):
        token = token_of(make_link(owner, allowed_domain="@Acme.COM"))
        body = APIClient().get(f"/api/join/{token}/").json()
        assert body == {
            "tenant": "acme",
            "tenant_name": "Acme",
            "role": "member",
            "allowed_domain": "acme.com",
        }

    def test_join(self, owner, acme, login):
        body = make_link(owner, max_uses=2)
        newcomer()
        response = signed_in(login, "nina").post(f"/api/join/{token_of(body)}/")
        assert response.status_code == 200 and response.json()["slug"] == "acme"
        membership = Membership.objects.get(user__username="nina", tenant=acme)
        assert membership.role == "member"
        assert InviteLink.all_tenants.get(pk=body["id"]).uses == 1
        event = AuditEvent.all_tenants.get(tenant=acme, action="member.joined")
        assert event.data == {"role": "member", "via": "invite_link"}

    def test_joining_twice_is_harmless_and_free(self, owner, login):
        body = make_link(owner, max_uses=1)
        newcomer()
        client = signed_in(login, "nina")
        assert client.post(f"/api/join/{token_of(body)}/").status_code == 200
        # Used up for others, but a member who clicks again is just told they're in.
        newcomer("omar")
        assert signed_in(login, "omar").post(f"/api/join/{token_of(body)}/").status_code == 404

    def test_a_member_already_in_does_not_use_it_up(self, owner, alice, acme, client_for):
        body = make_link(owner, max_uses=1)
        response = client_for("alice", "acme").post(f"/api/join/{token_of(body)}/")
        assert response.status_code == 200
        assert InviteLink.all_tenants.get(pk=body["id"]).uses == 0

    def test_expired_links_and_unknown_tokens_look_alike(self, owner, login):
        body = make_link(owner)
        InviteLink.all_tenants.update(expires_at=timezone.now() - timedelta(seconds=1))
        newcomer()
        client = signed_in(login, "nina")
        expired = client.post(f"/api/join/{token_of(body)}/")
        unknown = client.post("/api/join/x" + "a" * 30 + "/")
        assert expired.status_code == unknown.status_code == 404
        assert expired.json() == unknown.json()
        assert client.get("/api/join/short/").status_code == 404

    def test_closed_tenants_cannot_be_joined(self, owner, acme, login):
        body = make_link(owner)
        type(acme).objects.filter(pk=acme.pk).update(is_active=False)
        newcomer()
        assert signed_in(login, "nina").post(f"/api/join/{token_of(body)}/").status_code == 404

    def test_domain_must_be_a_confirmed_address(self, owner, acme, login):
        token = token_of(make_link(owner, allowed_domain="acme.com"))
        newcomer("nina", email="nina@acme.com")  # Not confirmed yet.
        response = signed_in(login, "nina").post(f"/api/join/{token}/")
        assert response.status_code == 400 and response.json()["code"] == "domain_mismatch"
        newcomer("omar", email="omar@evil-acme.com", verified=True)
        assert signed_in(login, "omar").post(f"/api/join/{token}/").status_code == 400
        newcomer("pia", email="pia@acme.com", verified=True)
        assert signed_in(login, "pia").post(f"/api/join/{token}/").status_code == 200

    def test_joining_takes_a_plan_seat(self, owner, acme, login, settings):
        settings.PLANS = {"tiny": {"label": "Tiny", "limits": {"members": 1}}}
        acme.plan = "tiny"
        acme.save()
        token = token_of(make_link(owner))
        newcomer()
        response = signed_in(login, "nina").post(f"/api/join/{token}/")
        assert response.status_code == 403 and response.json()["code"] == "plan_limit"

    def test_another_tenants_member_can_join(self, owner, bob, client_for):
        """bob is signed in to globex; the link still takes him into acme."""
        token = token_of(make_link(owner))
        response = client_for("bob", "globex").post(f"/api/join/{token}/")
        assert response.status_code == 200 and response.json()["slug"] == "acme"

    def test_join_needs_sign_in(self, owner):
        token = token_of(make_link(owner))
        assert APIClient().post(f"/api/join/{token}/").status_code == 401


@pytest.mark.django_db
class TestReviewRules:
    def test_a_link_stops_when_its_maker_loses_the_right(self, owner, bob, acme, client_for):
        admin_membership = Membership.objects.create(user=bob, tenant=acme, role="admin")
        token = token_of(make_link(client_for("bob", "acme")))
        assert APIClient().get(f"/api/join/{token}/").status_code == 200
        admin_membership.role = "member"
        admin_membership.save()
        assert APIClient().get(f"/api/join/{token}/").status_code == 404
        admin_membership.role = "admin"
        admin_membership.save()
        assert APIClient().get(f"/api/join/{token}/").status_code == 200
        admin_membership.delete()
        assert APIClient().get(f"/api/join/{token}/").status_code == 404

    def test_an_admin_link_needs_its_maker_to_stay_owner(self, owner, alice, bob, acme):
        token = token_of(make_link(owner, role="admin"))
        Membership.objects.create(user=bob, tenant=acme, role="owner")
        Membership.objects.filter(user=alice, tenant=acme).update(role="admin")
        assert APIClient().get(f"/api/join/{token}/").status_code == 404

    def test_a_pending_invitation_does_not_block_its_own_seat(self, owner, acme, login, settings):
        settings.PLANS = {"duo": {"label": "Duo", "limits": {"members": 2}}}
        acme.plan = "duo"
        acme.save()
        nina = newcomer()
        assert owner.post("/api/invitations/", {"user": "nina"}, format="json").status_code == 201
        assert Invitation.all_tenants.filter(tenant=acme, invitee=nina).exists()
        token = token_of(make_link(owner))
        assert signed_in(login, "nina").post(f"/api/join/{token}/").status_code == 200
        assert not Invitation.all_tenants.filter(tenant=acme, invitee=nina).exists()

    def test_join_has_its_own_rate_limit(self, owner, alice, api, monkeypatch):
        monkeypatch.setattr(
            SimpleRateThrottle,
            "THROTTLE_RATES",
            {**SimpleRateThrottle.THROTTLE_RATES, "join_ip": "2/min", "auth_ip": "2/min"},
        )
        token = token_of(make_link(owner))
        anyone = APIClient()
        assert [anyone.get(f"/api/join/{token}/").status_code for _ in range(3)] == [
            200,
            200,
            429,
        ]
        # Sign-ins from the same address still have their own budget.
        body = {"username": "alice", "password": PASSWORD}
        assert api.post("/api/auth/login/", body, format="json").status_code == 200


SIGNUP = "/api/auth/signup/"


@pytest.mark.django_db
class TestSignupFromALink:
    def body(self, **extra):
        return {"username": "nina", "email": "nina@example.com", "password": PASSWORD, **extra}

    def test_signs_up_without_a_tenant_then_joins(self, owner, acme, api):
        token = token_of(make_link(owner))
        response = api.post(SIGNUP, self.body(invite_token=token), format="json")
        assert response.status_code == 201, response.content
        assert response.json()["tenant"] is None and response.json()["tenants"] == []
        nina = get_user_model().objects.get(username="nina")
        assert not Membership.objects.filter(user=nina).exists()
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {response.json()['access']}")
        assert client.post(f"/api/join/{token}/").json()["slug"] == "acme"

    def test_a_dead_link_is_refused_before_the_account_exists(self, api):
        response = api.post(SIGNUP, self.body(invite_token="x" * 32), format="json")
        assert response.status_code == 400 and "invite_token" in response.json()
        assert not get_user_model().objects.filter(username="nina").exists()

    def test_without_a_link_the_tenant_is_still_required(self, api):
        response = api.post(SIGNUP, self.body(), format="json")
        assert response.status_code == 400
        assert set(response.json()) >= {"tenant_slug", "tenant_name"}
