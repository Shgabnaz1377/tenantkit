"""Fixes from the fourth pass over accounts and tenancy."""

import threading

import pytest
from django.contrib.auth import get_user_model
from django.db import connection

from tenancy import members
from tenancy.models import Membership, Tenant

from .conftest import PASSWORD, _user
from .test_two_factor import code_now, enable

CLOSE = "/api/tenant/close/"


@pytest.mark.django_db
class TestClosingWithTwoFactor:
    def test_needs_a_code(self, alice, acme, client_for):
        session = client_for("alice", "acme")
        secret, _ = enable(alice)
        body = {"slug": "acme", "password": PASSWORD}
        response = session.post(CLOSE, body, format="json")
        assert response.status_code == 400 and "code" in response.json()
        assert Tenant.objects.get(pk=acme.pk).is_active
        response = session.post(CLOSE, {**body, "code": "000000"}, format="json")
        assert response.status_code == 400
        assert Tenant.objects.get(pk=acme.pk).is_active
        response = session.post(CLOSE, {**body, "code": code_now(secret)}, format="json")
        assert response.status_code == 204
        assert not Tenant.objects.get(pk=acme.pk).is_active


@pytest.mark.django_db
def test_a_fullwidth_username_is_taken_like_its_plain_form(api, alice):
    fullwidth = "\uff21\uff2c\uff29\uff23\uff25"  # "ALICE" in fullwidth letters.
    response = api.post(
        "/api/auth/signup/",
        {
            "username": fullwidth,
            "email": "other@example.com",
            "password": "a-long-enough-pass-1",
            "tenant_slug": "other",
            "tenant_name": "Other",
        },
        format="json",
    )
    assert response.status_code == 400
    assert "username" in response.json()
    assert get_user_model().objects.filter(username__iexact="alice").count() == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.skipif(connection.vendor != "postgresql", reason="SQLite has no row locks")
def test_two_owner_changes_at_once_do_not_deadlock(acme):
    owners = [_user(f"o{i}", a=(acme, Membership.Role.OWNER)) for i in range(4)]
    rows = [Membership.objects.get(user=u, tenant=acme) for u in owners]
    # Owner 1 demotes owner 2 while owner 0 removes owner 3: with the old order
    # each held its own two rows and waited for the other's.
    jobs = [
        lambda: members.change_role(rows[1], rows[2], "member"),
        lambda: members.remove_member(rows[0], rows[3]),
    ]
    errors = []
    barrier = threading.Barrier(2)

    def run(job):
        from tenancy.context import tenant_context

        try:
            barrier.wait()
            with tenant_context(acme):
                job()
        except Exception as exc:
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=run, args=(job,)) for job in jobs]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert errors == []
    roles = dict(Membership.objects.filter(tenant=acme).values_list("user__username", "role"))
    assert roles.get("o2") == "member" and "o3" not in roles
