"""Members API: who may add, re-role and remove members of a tenant."""

import pytest
from django.contrib.auth import get_user_model

from tenancy.models import Membership

from .conftest import PASSWORD

URL = "/api/members/"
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
def dave(db):
    """A user with no tenant at all."""
    return get_user_model().objects.create_user(
        username="dave", email="Dave@Example.com", password=PASSWORD
    )


def membership(user, tenant):
    return Membership.objects.get(user=user, tenant=tenant)


@pytest.mark.django_db
class TestList:
    def test_member_sees_only_own_tenant(self, alice, bob, client_for):
        response = client_for("bob", "globex").get(URL)
        assert response.status_code == 200
        assert {m["username"] for m in response.json()} == {"alice", "bob"}

    def test_list_has_roles(self, alice, carol, client_for):
        data = client_for("alice", "acme").get(URL).json()
        assert {m["username"]: m["role"] for m in data} == {"alice": "owner", "carol": "admin"}
        assert {m["username"]: m["is_you"] for m in data} == {"alice": True, "carol": False}

    def test_anonymous_is_401(self, api, acme):
        assert api.get(URL, HTTP_X_TENANT="acme").status_code == 401

    def test_other_tenants_membership_is_404(self, alice, bob, carol, client_for):
        other = membership(carol, carol.memberships.get().tenant)
        response = client_for("bob", "globex").get(f"{URL}{other.pk}/")
        assert response.status_code == 404


@pytest.mark.django_db
class TestAdd:
    def test_admin_adds_by_username(self, carol, dave, client_for):
        response = client_for("carol", "acme").post(URL, {"user": "dave"}, format="json")
        assert response.status_code == 201, response.content
        assert response.json()["role"] == "member"
        assert Membership.objects.filter(user=dave, tenant__slug="acme").exists()

    def test_lookup_by_email_is_case_insensitive(self, carol, dave, client_for):
        response = client_for("carol", "acme").post(
            URL, {"user": "dave@example.com", "role": "admin"}, format="json"
        )
        assert response.status_code == 201, response.content
        assert response.json()["role"] == "admin"

    def test_plain_member_cannot_add(self, alice, dave, client_for):
        response = client_for("alice", "globex").post(URL, {"user": "dave"}, format="json")
        assert response.status_code == 403

    def test_only_owner_can_add_owner(self, alice, carol, dave, client_for):
        denied = client_for("carol", "acme").post(
            URL, {"user": "dave", "role": "owner"}, format="json"
        )
        assert denied.status_code == 403
        allowed = client_for("alice", "acme").post(
            URL, {"user": "dave", "role": "owner"}, format="json"
        )
        assert allowed.status_code == 201

    def test_unknown_user_is_404(self, alice, client_for):
        response = client_for("alice", "acme").post(URL, {"user": "nobody"}, format="json")
        assert response.status_code == 404

    def test_existing_member_is_400(self, alice, carol, client_for):
        response = client_for("alice", "acme").post(URL, {"user": "carol"}, format="json")
        assert response.status_code == 400

    def test_invalid_role_is_400(self, alice, dave, client_for):
        response = client_for("alice", "acme").post(
            URL, {"user": "dave", "role": "superuser"}, format="json"
        )
        assert response.status_code == 400

    def test_added_member_can_switch_in_without_password(self, alice, dave, client_for, login, api):
        client_for("alice", "acme").post(URL, {"user": "dave"}, format="json")
        refresh = login("dave")["refresh"]
        response = api.post(
            "/api/auth/refresh/", {"refresh": refresh, "tenant": "acme"}, format="json"
        )
        assert response.status_code == 200
        assert response.json()["tenant"]["slug"] == "acme"


@pytest.mark.django_db
class TestChangeRole:
    def test_admin_promotes_member_to_admin(self, alice, carol, dave, acme, client_for):
        target = Membership.objects.create(user=dave, tenant=acme)
        response = client_for("carol", "acme").patch(
            f"{URL}{target.pk}/", {"role": "admin"}, format="json"
        )
        assert response.status_code == 200, response.content
        target.refresh_from_db()
        assert target.role == Role.ADMIN

    def test_admin_cannot_touch_owner(self, alice, carol, acme, client_for):
        owner = membership(alice, acme)
        response = client_for("carol", "acme").patch(
            f"{URL}{owner.pk}/", {"role": "member"}, format="json"
        )
        assert response.status_code == 403

    def test_admin_cannot_make_owner(self, alice, carol, acme, client_for):
        response = client_for("carol", "acme").patch(
            f"{URL}{membership(carol, acme).pk}/", {"role": "owner"}, format="json"
        )
        assert response.status_code == 403

    def test_last_owner_cannot_step_down(self, alice, acme, client_for):
        response = client_for("alice", "acme").patch(
            f"{URL}{membership(alice, acme).pk}/", {"role": "admin"}, format="json"
        )
        assert response.status_code == 400
        assert membership(alice, acme).role == Role.OWNER

    def test_owner_can_hand_over_ownership(self, alice, carol, acme, client_for):
        client = client_for("alice", "acme")
        promote = client.patch(f"{URL}{membership(carol, acme).pk}/", {"role": "owner"})
        assert promote.status_code == 200
        demote = client.patch(f"{URL}{membership(alice, acme).pk}/", {"role": "member"})
        assert demote.status_code == 200
        assert membership(alice, acme).role == Role.MEMBER

    def test_demotion_takes_effect_on_next_request(self, alice, carol, acme, client_for):
        carol_client = client_for("carol", "acme")
        client_for("alice", "acme").patch(
            f"{URL}{membership(carol, acme).pk}/", {"role": "member"}, format="json"
        )
        # Carol's access token still says "admin"; the server must not trust it.
        response = carol_client.patch("/api/tenant/theme/", {"primary_color": "#000000"})
        assert response.status_code == 403

    def test_put_is_not_allowed(self, alice, acme, client_for):
        response = client_for("alice", "acme").put(
            f"{URL}{membership(alice, acme).pk}/", {"role": "owner"}, format="json"
        )
        assert response.status_code == 405


@pytest.mark.django_db
class TestRemove:
    def test_admin_removes_member(self, alice, carol, dave, acme, client_for):
        target = Membership.objects.create(user=dave, tenant=acme)
        response = client_for("carol", "acme").delete(f"{URL}{target.pk}/")
        assert response.status_code == 204
        assert not Membership.objects.filter(pk=target.pk).exists()

    def test_removed_member_loses_access_immediately(self, alice, bob, globex, client_for):
        alice_client = client_for("alice", "globex")
        client_for("bob", "globex").delete(f"{URL}{membership(alice, globex).pk}/")
        response = alice_client.get("/api/projects/")
        assert response.status_code == 401
        assert response.json()["code"] == "membership_revoked"

    def test_admin_cannot_remove_owner(self, alice, carol, acme, client_for):
        response = client_for("carol", "acme").delete(f"{URL}{membership(alice, acme).pk}/")
        assert response.status_code == 403

    def test_plain_member_cannot_remove_others(self, alice, bob, globex, client_for):
        response = client_for("alice", "globex").delete(f"{URL}{membership(bob, globex).pk}/")
        assert response.status_code == 403

    def test_member_can_leave(self, alice, globex, client_for):
        response = client_for("alice", "globex").delete(f"{URL}{membership(alice, globex).pk}/")
        assert response.status_code == 204
        assert not Membership.objects.filter(user=alice, tenant=globex).exists()

    def test_last_owner_cannot_leave(self, alice, acme, client_for):
        response = client_for("alice", "acme").delete(f"{URL}{membership(alice, acme).pk}/")
        assert response.status_code == 400
        assert Membership.objects.filter(user=alice, tenant=acme).exists()

    def test_owner_can_leave_when_another_owner_exists(self, alice, dave, acme, client_for):
        Membership.objects.create(user=dave, tenant=acme, role=Role.OWNER)
        response = client_for("alice", "acme").delete(f"{URL}{membership(alice, acme).pk}/")
        assert response.status_code == 204
