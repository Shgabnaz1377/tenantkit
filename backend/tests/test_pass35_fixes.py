"""Fixes from the 35th bug-hunt pass (backend)."""

import threading

import pytest
from django.contrib.auth import get_user_model
from django.db import connection, transaction

from accounts.models import EmailPreferences
from apikeys.models import ApiKey
from audit.log import Action
from audit.models import AuditEvent
from tenancy.models import Membership

from .conftest import PASSWORD, _user
from .test_api_keys import make_key
from .test_invite_links import LINKS

pytestmark = pytest.mark.django_db


def test_ending_every_session_logs_each_api_key_it_removes(alice, client_for):
    acme = client_for("alice", "acme")
    make_key(acme, name="CI")
    make_key(client_for("alice", "globex"), name="Deploy")
    response = acme.post(
        "/api/auth/password/",
        {"current_password": PASSWORD, "new_password": "a much newer pass 42"},
        format="json",
    )
    assert response.status_code == 200, response.content
    assert not ApiKey.all_tenants.filter(user=alice).exists()
    logged = AuditEvent.all_tenants.filter(action=Action.API_KEY_REVOKED)
    assert sorted((e.tenant.slug, e.data["name"], e.data["reason"]) for e in logged) == [
        ("acme", "CI", "sessions_ended"),
        ("globex", "Deploy", "sessions_ended"),
    ]


def test_signing_in_ignores_the_case_of_the_username(alice, api):
    response = api.post(
        "/api/auth/login/", {"username": "ALICE", "password": PASSWORD}, format="json"
    )
    assert response.status_code == 200, response.content
    assert response.json()["user"]["username"] == "alice"


def test_names_differing_only_in_case_still_sign_in_exactly(acme, api):
    # From before signup refused such names: neither may sign in as the other.
    _user("Max")
    get_user_model().objects.create_user(username="max", email="m2@example.com", password="x")
    response = api.post(
        "/api/auth/login/", {"username": "Max", "password": PASSWORD}, format="json"
    )
    assert response.status_code == 200, response.content
    assert response.json()["user"]["username"] == "Max"
    response = api.post(
        "/api/auth/login/", {"username": "MAX", "password": PASSWORD}, format="json"
    )
    assert response.status_code == 401


def test_a_link_whose_maker_was_demoted_is_listed_as_not_working(alice, acme, client_for):
    carol = _user("carol", a=(acme, Membership.Role.ADMIN))
    made = client_for("carol", "acme").post(LINKS, {"role": "member"}, format="json")
    assert made.status_code == 201, made.content
    assert made.json()["usable"] is True
    Membership.objects.filter(user=carol, tenant=acme).update(role=Membership.Role.MEMBER)
    listed = client_for("alice", "acme").get(LINKS).json()
    rows = listed["results"] if isinstance(listed, dict) else listed
    assert [row["usable"] for row in rows] == [False]


def test_saving_one_mail_preference_keeps_another_saved_meanwhile(alice, client_for, monkeypatch):
    from accounts import views

    session = client_for("alice", "acme")
    real = views.EmailPreferencesView._prefs

    def stale(self, user):
        loaded = real(self, user)
        # Another box saved while this request was on its way.
        EmailPreferences.objects.update_or_create(user=user, defaults={"mentions": False})
        return loaded

    monkeypatch.setattr(views.EmailPreferencesView, "_prefs", stale)
    response = session.patch("/api/auth/preferences/", {"due_reminders": False}, format="json")
    assert response.status_code == 200, response.content
    prefs = EmailPreferences.objects.get(user=alice)
    assert (prefs.mentions, prefs.due_reminders) == (False, False)


@pytest.mark.django_db(transaction=True)
@pytest.mark.skipif(connection.vendor != "postgresql", reason="SQLite runs one writer at a time")
def test_a_held_address_waits_for_the_holder(acme):
    from accounts import locks

    got = []

    def other():
        try:
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(
                    "SELECT pg_try_advisory_xact_lock(hashtextextended(%s || UPPER(%s), 0))",
                    ["tenantkit.email:", "x@acme.com"],
                )
                got.append(cursor.fetchone()[0])
        finally:
            connection.close()

    with transaction.atomic():
        locks.hold("email", "X@Acme.com")  # Folded: the same address in any case.
        thread = threading.Thread(target=other)
        thread.start()
        thread.join(timeout=30)
    assert got == [False]


@pytest.mark.skipif(connection.vendor != "postgresql", reason="SQLite folds ASCII only")
def test_spellings_of_one_name_share_the_failed_sign_in_budget(acme, api, monkeypatch):
    with connection.cursor() as cursor:
        cursor.execute("SELECT UPPER(%s)", ["\u017fam"])
        if cursor.fetchone()[0] != "SAM":
            pytest.skip("This database's locale doesn't fold a long s")
    from rest_framework.throttling import SimpleRateThrottle

    monkeypatch.setattr(
        SimpleRateThrottle,
        "THROTTLE_RATES",
        {**SimpleRateThrottle.THROTTLE_RATES, "auth_user_failures": "2/min"},
    )
    _user("sam")
    # "\u017fam" (a long s) is "sam" to the database, not to Python's lower().
    codes = [
        api.post("/api/auth/login/", {"username": name, "password": "no"}).status_code
        for name in ["sam", "\u017fam", "\u017fam"]
    ]
    assert codes == [401, 401, 429]


def test_a_username_with_a_nul_is_refused_not_a_crash(acme, api):
    response = api.post("/api/auth/login/", {"username": "a\x00b", "password": "x"}, format="json")
    assert response.status_code == 400, response.content


@pytest.mark.skipif(connection.vendor != "postgresql", reason="SQLite folds ASCII only")
def test_padding_a_spelling_does_not_get_a_budget_of_its_own(acme, api, monkeypatch):
    with connection.cursor() as cursor:
        cursor.execute("SELECT UPPER(%s)", ["\u017fam"])
        if cursor.fetchone()[0] != "SAM":
            pytest.skip("This database's locale doesn't fold a long s")
    from rest_framework.throttling import SimpleRateThrottle

    monkeypatch.setattr(
        SimpleRateThrottle,
        "THROTTLE_RATES",
        {**SimpleRateThrottle.THROTTLE_RATES, "auth_user_failures": "2/min"},
    )
    _user("sam")
    codes = [
        api.post("/api/auth/login/", {"username": name, "password": "no"}).status_code
        for name in ["sam", " \u017fam", " \u017fam "]
    ]
    assert codes == [401, 401, 429]


def test_a_username_with_a_lone_surrogate_is_refused_not_a_crash(acme, api):
    body = '{"username": "\\ud800", "password": "x"}'
    response = api.post("/api/auth/login/", body, content_type="application/json")
    assert response.status_code == 400, response.content


def test_look_alike_usernames_are_never_guessed_between(acme):
    from accounts.emails import find_account
    from tenancy.members import resolve_invitee

    _user("Max")
    max_ = get_user_model().objects.create_user(username="max", email="m2@example.com")
    for find in (find_account, resolve_invitee):
        assert find("max") == max_
        assert find("MAX") is None


def test_signing_in_with_the_name_as_typed_at_sign_up(acme, api):
    fullwidth = "\uff22\uff2f\uff22"  # Stored as "BOB" (NFKC).
    get_user_model().objects.create_user(username="BOB", email="bob@x.io", password=PASSWORD)
    response = api.post(
        "/api/auth/login/", {"username": fullwidth, "password": PASSWORD}, format="json"
    )
    assert response.status_code == 200, response.content


def test_handing_on_never_guesses_between_look_alike_members(acme):
    from projects.ownership import new_owner

    _user("Max", a=(acme, Membership.Role.MEMBER))
    max_ = get_user_model().objects.create_user(username="max", email="m2@example.com")
    Membership.objects.create(user=max_, tenant=acme, role=Membership.Role.MEMBER)
    assert new_owner(acme, "max") == max_


def test_inviting_a_look_alike_name_reaches_the_exact_one(alice, acme):
    from tenancy.members import invite
    from tenancy.models import Invitation

    _user("alice2")  # Unrelated.
    older = get_user_model().objects.create_user(username="Alice", email="a2@example.com")
    owner = Membership.objects.get(user=alice, tenant=acme)
    from tenancy.context import tenant_context

    with tenant_context(acme):
        invite(owner, "Alice", "member")
        invitation = Invitation.objects.get()
    assert invitation.invitee_id == older.pk


@pytest.mark.parametrize(
    "path, body",
    [
        ("/api/invitations/", {"user": "\ud800", "role": "member"}),
        ("/api/auth/password-reset/", {"user": "\ud800"}),
    ],
)
def test_names_the_database_cannot_take_are_refused_not_a_crash(alice, client_for, path, body):
    import json

    session = client_for("alice", "acme")
    response = session.post(path, json.dumps(body), content_type="application/json")
    assert response.status_code < 500, response.content


def test_a_fullwidth_name_and_its_plain_form_are_one_invitation(alice, acme):
    from tenancy.context import tenant_context
    from tenancy.members import invite
    from tenancy.models import Invitation

    _user("bob")
    owner = Membership.objects.get(user=alice, tenant=acme)
    with tenant_context(acme):
        invite(owner, "\uff42\uff4f\uff42", "member")
        invite(owner, "bob", "member")
        assert list(Invitation.objects.values_list("identifier", flat=True)) == ["bob"]


def test_a_tenant_the_database_cannot_take_is_refused_not_a_crash(alice, api):
    import json

    body = json.dumps({"username": "alice", "password": PASSWORD, "tenant": chr(0xD800)})
    response = api.post("/api/auth/login/", body, content_type="application/json")
    assert response.status_code == 400, response.content
