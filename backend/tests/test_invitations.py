"""Invitations: nobody joins a tenant without accepting, and inviting can't probe accounts."""

from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from accounts.emails import mark_verified
from tenancy.context import tenant_context
from tenancy.models import Invitation, Membership

from .conftest import PASSWORD

URL = "/api/invitations/"
MINE = "/api/me/invitations/"
Role = Membership.Role


@pytest.fixture
def carol(acme):
    """Admin of acme."""
    user = get_user_model().objects.create_user(
        username="carol", email="carol@example.com", password=PASSWORD
    )
    Membership.objects.create(user=user, tenant=acme, role=Role.ADMIN)
    return user


@pytest.fixture
def dave(globex):
    """Member of globex only (so he can sign in), not of acme. Email verified."""
    user = get_user_model().objects.create_user(
        username="dave", email="Dave@Example.com", password=PASSWORD
    )
    Membership.objects.create(user=user, tenant=globex)
    mark_verified(user)
    return user


def invite(client, user, role="member"):
    return client.post(URL, {"user": user, "role": role}, format="json")


@pytest.mark.django_db
class TestInviting:
    def test_invite_does_not_add_a_member(self, alice, dave, acme, client_for):
        response = invite(client_for("alice", "acme"), "dave")
        assert response.status_code == 201, response.content
        assert response.json()["identifier"] == "dave"
        assert not Membership.objects.filter(user=dave, tenant=acme).exists()

    def test_response_is_the_same_for_unknown_accounts(self, alice, dave, client_for):
        client = client_for("alice", "acme")
        known = invite(client, "dave").json()
        unknown = invite(client, "nobody-at-all").json()
        assert known.keys() == unknown.keys()
        assert "invitee" not in known and "email" not in known

    def test_admin_list_does_not_reveal_matches(self, alice, dave, client_for):
        client = client_for("alice", "acme")
        invite(client, "dave")
        invite(client, "ghost")
        listed = client.get(URL).json()
        assert {i["identifier"] for i in listed} == {"dave", "ghost"}
        assert all(
            set(i) == {"id", "identifier", "role", "invited_by", "created_at", "expires_at"}
            for i in listed
        )

    def test_plain_member_cannot_invite(self, alice, dave, client_for):
        assert invite(client_for("alice", "globex"), "carol").status_code == 403

    def test_only_owner_can_invite_owner(self, alice, carol, dave, client_for):
        assert invite(client_for("carol", "acme"), "dave", "owner").status_code == 403
        assert invite(client_for("alice", "acme"), "dave", "owner").status_code == 201

    def test_existing_member_is_400(self, alice, carol, client_for):
        assert invite(client_for("alice", "acme"), "carol").status_code == 400

    def test_reinvite_replaces_the_old_invitation(self, alice, dave, acme, client_for):
        client = client_for("alice", "acme")
        invite(client, "dave", "member")
        invite(client, "DAVE", "admin")
        with tenant_context(acme):
            (invitation,) = Invitation.objects.all()
        assert (invitation.identifier, invitation.role) == ("dave", "admin")

    def test_sending_again_renews_it(self, alice, dave, acme, client_for):
        """What "Send again" on the Members page does: a fresh expiry and one fresh notice."""
        from datetime import timedelta

        from django.utils import timezone

        from notifications.models import Notification

        client = client_for("alice", "acme")
        invite(client, "dave", "admin")
        with tenant_context(acme):
            Invitation.objects.update(expires_at=timezone.now() + timedelta(hours=1))
        invite(client, "dave", "admin")
        with tenant_context(acme):
            (invitation,) = Invitation.objects.all()
        assert invitation.expires_at > timezone.now() + timedelta(days=6)
        assert Notification.objects.filter(user=dave, kind="invitation").count() == 1

    def test_admin_can_revoke(self, alice, dave, client_for):
        client = client_for("alice", "acme")
        invitation_id = invite(client, "dave").json()["id"]
        assert client.delete(f"{URL}{invitation_id}/").status_code == 204
        assert client_for("dave", "globex").get(MINE).json() == []

    def test_other_tenant_cannot_see_or_revoke(self, alice, bob, dave, client_for):
        invitation_id = invite(client_for("alice", "acme"), "dave").json()["id"]
        bobs = client_for("bob", "globex")
        assert bobs.get(URL).json() == []
        assert bobs.delete(f"{URL}{invitation_id}/").status_code == 404


@pytest.mark.django_db
class TestEmailMatching:
    def test_email_matches_case_insensitively(self, alice, dave, client_for):
        invite(client_for("alice", "acme"), "dave@example.com")
        assert len(client_for("dave", "globex").get(MINE).json()) == 1

    def test_email_never_matches_a_username(self, alice, globex, client_for):
        # Someone registered another person's address as a *username* (old data;
        # sign-up now refuses "@"). The invitation must not go to them.
        squatter = get_user_model().objects.create_user(
            username="ceo@corp.com", email="squatter@evil.com", password=PASSWORD
        )
        Membership.objects.create(user=squatter, tenant=globex)
        invite(client_for("alice", "acme"), "ceo@corp.com")
        assert client_for("ceo@corp.com", "globex").get(MINE).json() == []

    def test_unverified_email_matches_nobody(self, alice, globex, client_for):
        # Anyone can type any address at sign-up. Until it is verified, an
        # invitation to that address must not reach the account that typed it.
        squatter = get_user_model().objects.create_user(
            username="squatter", email="ceo@corp.com", password=PASSWORD
        )
        Membership.objects.create(user=squatter, tenant=globex)
        invite(client_for("alice", "acme"), "ceo@corp.com")
        assert client_for("squatter", "globex").get(MINE).json() == []

    def test_verification_of_another_address_does_not_count(self, alice, dave, client_for):
        dave.email = "dave@new.example.com"  # Changed after verifying the old one.
        dave.save()
        invite(client_for("alice", "acme"), "dave@new.example.com")
        assert client_for("dave", "globex").get(MINE).json() == []

    def test_ambiguous_email_matches_nobody(self, alice, globex, client_for):
        for name in ("twin1", "twin2"):
            user = get_user_model().objects.create_user(
                username=name, email="shared@example.com", password=PASSWORD
            )
            Membership.objects.create(user=user, tenant=globex)
            mark_verified(user)
        invite(client_for("alice", "acme"), "shared@example.com")
        assert client_for("twin1", "globex").get(MINE).json() == []


@pytest.mark.django_db
class TestAccepting:
    def test_invitee_sees_and_accepts(self, alice, dave, acme, client_for, api, login):
        invite(client_for("alice", "acme"), "dave", "admin")
        daves = client_for("dave", "globex")
        (offer,) = daves.get(MINE).json()
        assert (offer["tenant"], offer["role"], offer["invited_by"]) == ("acme", "admin", "alice")

        response = daves.post(f"{MINE}{offer['id']}/accept/")
        assert response.status_code == 200
        assert response.json()["slug"] == "acme"
        assert Membership.objects.get(user=dave, tenant=acme).role == Role.ADMIN
        assert daves.get(MINE).json() == []

        # The same SSO refresh token now opens acme too.
        refresh = login("dave")["refresh"]
        switched = api.post(
            "/api/auth/refresh/", {"refresh": refresh, "tenant": "acme"}, format="json"
        )
        assert switched.status_code == 200

    def test_decline_removes_it(self, alice, dave, acme, client_for):
        invite(client_for("alice", "acme"), "dave")
        daves = client_for("dave", "globex")
        (offer,) = daves.get(MINE).json()
        assert daves.post(f"{MINE}{offer['id']}/decline/").status_code == 204
        assert not Membership.objects.filter(user=dave, tenant=acme).exists()
        assert daves.get(MINE).json() == []
        assert daves.post(f"{MINE}{offer['id']}/accept/").status_code == 404

    def test_decline_is_invisible_to_the_inviters(self, alice, dave, client_for):
        # If a decline removed the invitation, admins could tell "dave" is a real
        # account. It stays listed, exactly like one for an unknown identifier.
        client = client_for("alice", "acme")
        invite(client, "dave")
        invite(client, "ghost")
        daves = client_for("dave", "globex")
        (offer,) = daves.get(MINE).json()
        daves.post(f"{MINE}{offer['id']}/decline/")
        assert {i["identifier"] for i in client.get(URL).json()} == {"dave", "ghost"}

    def test_cannot_accept_someone_elses_invitation(self, alice, bob, dave, acme, client_for):
        invite(client_for("alice", "acme"), "dave")
        (offer,) = client_for("dave", "globex").get(MINE).json()
        response = client_for("bob", "globex").post(f"{MINE}{offer['id']}/accept/")
        assert response.status_code == 404
        assert not Membership.objects.filter(user=bob, tenant=acme).exists()

    def test_expired_invitation_cannot_be_accepted(self, alice, dave, client_for):
        invite(client_for("alice", "acme"), "dave")
        Invitation.all_tenants.update(expires_at=timezone.now() - timedelta(seconds=1))
        daves = client_for("dave", "globex")
        assert daves.get(MINE).json() == []
        invitation_id = Invitation.all_tenants.get().pk
        assert daves.post(f"{MINE}{invitation_id}/accept/").status_code == 404

    def test_invitation_to_an_inactive_tenant_is_hidden(self, alice, dave, acme, client_for):
        invite(client_for("alice", "acme"), "dave")
        acme.is_active = False
        acme.save()
        assert client_for("dave", "globex").get(MINE).json() == []

    def test_anonymous_gets_401(self, api, db):
        assert api.get(MINE).status_code == 401


@pytest.mark.django_db
def test_signup_refuses_at_sign_in_username(api):
    response = api.post(
        "/api/auth/signup/",
        {
            "username": "ceo@corp.com",
            "email": "x@example.com",
            "password": "a-long-unusual-passphrase",
            "tenant_slug": "x",
            "tenant_name": "X",
        },
        format="json",
    )
    assert response.status_code == 400
    assert "username" in response.json()


@pytest.mark.django_db
class TestInvitationRulesFromReview:
    def test_admin_cannot_replace_an_owner_invitation(self, alice, carol, dave, acme, client_for):
        invite(client_for("alice", "acme"), "dave", "owner")
        response = invite(client_for("carol", "acme"), "dave", "member")
        assert response.status_code == 403
        with tenant_context(acme):
            assert Invitation.objects.get().role == Role.OWNER

    def test_owner_invitation_dies_with_the_inviters_ownership(self, alice, dave, acme, client_for):
        invite(client_for("alice", "acme"), "dave", "owner")
        # Alice hands over ownership and is demoted to admin before dave accepts.
        erin = get_user_model().objects.create_user(username="erin", password=PASSWORD)
        Membership.objects.create(user=erin, tenant=acme, role=Role.OWNER)
        Membership.objects.filter(user=alice, tenant=acme).update(role=Role.ADMIN)
        daves = client_for("dave", "globex")
        assert daves.get(MINE).json() == []
        invitation_id = Invitation.all_tenants.get().pk
        assert daves.post(f"{MINE}{invitation_id}/accept/").status_code == 404
        assert not Membership.objects.filter(user=dave, tenant=acme).exists()

    def test_member_invitation_dies_when_the_inviter_leaves(
        self, alice, carol, dave, acme, client_for
    ):
        invite(client_for("carol", "acme"), "dave", "member")
        Membership.objects.filter(user=carol, tenant=acme).delete()
        assert client_for("dave", "globex").get(MINE).json() == []

    def test_admin_invitation_survives_while_inviter_is_admin(self, alice, carol, dave, client_for):
        invite(client_for("carol", "acme"), "dave", "admin")
        assert len(client_for("dave", "globex").get(MINE).json()) == 1

    def test_second_invitation_to_a_tenant_already_joined_is_hidden(
        self, alice, dave, acme, client_for
    ):
        client = client_for("alice", "acme")
        invite(client, "dave", "member")
        invite(client, "dave@example.com", "admin")
        daves = client_for("dave", "globex")
        offers = daves.get(MINE).json()
        assert len(offers) == 2
        daves.post(f"{MINE}{offers[0]['id']}/accept/")
        assert daves.get(MINE).json() == []
        second = offers[1]["id"]
        assert daves.post(f"{MINE}{second}/accept/").status_code == 404

    def test_deleting_the_invitee_keeps_the_invitation_listed(self, alice, dave, client_for):
        client = client_for("alice", "acme")
        invite(client, "dave")
        invite(client, "ghost")
        dave.delete()
        assert {i["identifier"] for i in client.get(URL).json()} == {"dave", "ghost"}

    def test_tenantless_user_can_accept(self, alice, acme, client_for, api):
        loner = get_user_model().objects.create_user(username="loner", password=PASSWORD)
        invite(client_for("alice", "acme"), "loner")
        session = api.post(
            "/api/auth/login/", {"username": "loner", "password": PASSWORD}, format="json"
        ).json()
        assert session["tenant"] is None
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {session['access']}")
        (offer,) = api.get(MINE).json()
        assert api.post(f"{MINE}{offer['id']}/accept/").status_code == 200
        assert Membership.objects.filter(user=loner, tenant=acme).exists()
