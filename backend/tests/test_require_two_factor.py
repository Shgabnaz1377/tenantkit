"""A tenant that asks every member to use two-factor sign-in."""

import pytest
from rest_framework.test import APIClient

from audit.models import AuditEvent
from tenancy.models import Membership

from .conftest import PASSWORD, _user
from .test_api_keys import make_key, with_key
from .test_two_factor import code_now, enable

SECURITY = "/api/tenant/security/"
REFRESH = "/api/auth/refresh/"
LOGIN = "/api/auth/login/"


def bearer(access, tenant=None):
    client = APIClient()
    headers = {"HTTP_X_TENANT": tenant} if tenant else {}
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}", **headers)
    return client


@pytest.fixture
def alice_2fa(alice):
    """alice (owner of acme) has two-factor on: (secret, recovery codes)."""
    return enable(alice)


@pytest.fixture
def secret(alice_2fa):
    return alice_2fa[0]


@pytest.fixture
def dave(acme):
    """A plain member of acme only, without two-factor."""
    return _user("dave", a=(acme, Membership.Role.MEMBER))


@pytest.fixture
def owner(alice, alice_2fa, api):
    """alice's session in acme (signed in with her code)."""
    from .test_two_factor import LOGIN_2FA

    challenge = api.post(
        LOGIN, {"username": "alice", "password": PASSWORD, "tenant": "acme"}, format="json"
    ).json()["challenge"]
    access = api.post(
        # A recovery code, so the current time step's code is left for the test.
        LOGIN_2FA,
        {"challenge": challenge, "code": alice_2fa[1][0]},
        format="json",
    ).json()["access"]
    return bearer(access, "acme")


def require(owner, secret, on=True, offset=0):
    # Codes are single-use: each change uses the next time step.
    return owner.patch(
        SECURITY, {"require_two_factor": on, "code": code_now(secret, offset)}, format="json"
    )


@pytest.mark.django_db
class TestTheSetting:
    def test_off_by_default_and_counts_who_lacks_it(self, owner, dave):
        body = owner.get(SECURITY).json()
        assert body == {"require_two_factor": False, "members_without_two_factor": 1}

    def test_an_owner_turns_it_on_and_off_with_a_code(self, owner, secret, acme):
        response = require(owner, secret)
        assert response.status_code == 200, response.content
        assert response.json()["require_two_factor"] is True
        acme.refresh_from_db()
        assert acme.require_two_factor is True
        assert require(owner, secret, on=False, offset=1).status_code == 200
        actions = list(
            AuditEvent.all_tenants.filter(tenant=acme)
            .order_by("id")
            .values_list("action", flat=True)
        )
        assert actions[-2:] == ["tenant.two_factor_required", "tenant.two_factor_optional"]

    def test_setting_it_to_what_it_is_logs_nothing(self, owner, secret, acme):
        assert require(owner, secret, on=False).status_code == 200
        assert not AuditEvent.all_tenants.filter(
            tenant=acme, action__startswith="tenant.two"
        ).exists()

    def test_needs_a_right_code(self, owner, acme):
        response = owner.patch(
            SECURITY, {"require_two_factor": True, "code": "000000"}, format="json"
        )
        assert response.status_code == 400
        assert "code" in response.json()
        acme.refresh_from_db()
        assert acme.require_two_factor is False

    def test_needs_a_code_at_all(self, owner):
        assert owner.patch(SECURITY, {"require_two_factor": True}, format="json").status_code == 400

    def test_the_owner_must_have_it_on_first(self, alice, client_for):
        session = client_for("alice", "acme")
        response = session.patch(
            SECURITY, {"require_two_factor": True, "code": "123456"}, format="json"
        )
        assert response.status_code == 400
        assert "your own account" in str(response.json())

    def test_admins_read_but_cannot_change(self, acme, client_for):
        _user("erin", a=(acme, Membership.Role.ADMIN))
        session = client_for("erin", "acme")
        assert session.get(SECURITY).status_code == 200
        response = session.patch(
            SECURITY, {"require_two_factor": True, "code": "123456"}, format="json"
        )
        assert response.status_code == 403

    def test_plain_members_cannot_read_it(self, alice, client_for):
        assert client_for("alice", "globex").get(SECURITY).status_code == 403

    def test_admins_see_who_has_it(self, owner, dave, client_for):
        rows = {m["username"]: m["two_factor"] for m in owner.get("/api/members/").json()}
        assert rows == {"alice": True, "dave": False}
        one = owner.get(f"/api/members/{Membership.objects.get(user=dave).pk}/").json()
        assert one["two_factor"] is False
        members_view = client_for("dave", "acme").get("/api/members/").json()
        assert {m["two_factor"] for m in members_view} == {None}


@pytest.fixture
def required(owner, secret, acme):
    assert require(owner, secret).status_code == 200
    acme.refresh_from_db()
    return acme


@pytest.mark.django_db
class TestMembersWithoutIt:
    def test_sign_in_skips_to_a_tenantless_session(self, required, dave, api):
        response = api.post(LOGIN, {"username": "dave", "password": PASSWORD}, format="json")
        body = response.json()
        assert body["tenant"] is None
        assert body["tenants"] == [
            {
                "slug": "acme",
                "name": "Acme",
                "role": "member",
                "onboarded": False,
                "requires_two_factor": True,
            }
        ]
        # The account pages still work, so dave can turn it on.
        assert bearer(body["access"]).get("/api/auth/2fa/").status_code == 200

    def test_naming_the_tenant_at_sign_in_also_gives_a_tenantless_session(
        self, required, dave, api
    ):
        body = api.post(
            LOGIN, {"username": "dave", "password": PASSWORD, "tenant": "acme"}, format="json"
        ).json()
        assert body["tenant"] is None
        assert body["access"]

    def test_sign_in_picks_a_tenant_that_doesnt_ask(self, required, dave, globex, api):
        Membership.objects.create(user=dave, tenant=globex)
        body = api.post(LOGIN, {"username": "dave", "password": PASSWORD}, format="json").json()
        assert body["tenant"]["slug"] == "globex"

    def test_switching_in_is_refused_with_a_code(self, required, dave, login, api):
        refresh = login("dave")["refresh"]
        response = api.post(REFRESH, {"refresh": refresh, "tenant": "acme"}, format="json")
        assert response.status_code == 403
        body = response.json()
        assert body["code"] == "two_factor_required"
        assert body["tenant"] == "acme"
        assert "Acme asks every member" in body["detail"]

    def test_a_refresh_naming_no_tenant_on_its_address_goes_tenantless(
        self, required, dave, login, api
    ):
        # On acme's own subdomain (or with X-Tenant) the request resolves to acme;
        # the Account page must keep working there, so the refresh carries on without it.
        refresh = login("dave")["refresh"]
        response = api.post(REFRESH, {"refresh": refresh}, format="json", HTTP_X_TENANT="acme")
        assert response.status_code == 200, response.content
        assert response.json()["tenant"] is None

    def test_a_token_from_before_stops_working_in_the_tenant(self, owner, secret, dave, login):
        tokens = login("dave", "acme")
        session = bearer(tokens["access"], "acme")
        assert session.get("/api/projects/").status_code == 200
        require(owner, secret)
        response = session.get("/api/projects/")
        assert response.status_code == 403
        assert response.json()["code"] == "two_factor_required"
        # But the account pages still answer, to turn it on.
        assert session.get("/api/auth/2fa/").status_code == 200

    def test_their_api_keys_stop_working(self, owner, secret, alice, dave, client_for):
        Membership.objects.filter(user=dave).update(role=Membership.Role.ADMIN)
        key = make_key(client_for("dave", "acme"))["key"]
        assert with_key(key).get("/api/projects/").status_code == 200
        require(owner, secret)
        response = with_key(key).get("/api/projects/")
        assert response.status_code == 403
        assert response.json()["code"] == "two_factor_required"

    def test_turning_it_on_lets_them_in(self, required, dave, login, api):
        refresh = login("dave")["refresh"]
        enable(dave)
        response = api.post(REFRESH, {"refresh": refresh, "tenant": "acme"}, format="json")
        assert response.status_code == 200
        assert response.json()["tenant"]["slug"] == "acme"

    def test_members_with_it_are_not_bothered(self, required, owner):
        assert owner.get("/api/projects/").status_code == 200

    def test_other_tenants_are_not_affected(self, required, alice, bob, client_for):
        assert client_for("bob", "globex").get("/api/projects/").status_code == 200
