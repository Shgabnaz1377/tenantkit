"""Fixes from the 57th bug-hunt pass (backend): a recovery code is used up only
by an action that really happens."""

import pytest

from accounts import two_factor
from accounts.models import RecoveryCode

from .test_require_two_factor import SECURITY, alice_2fa, owner  # noqa: F401  (fixtures)

pytestmark = pytest.mark.django_db


def unused(user):
    return RecoveryCode.objects.filter(user=user, used_at__isnull=True).count()


def test_asking_for_the_rule_already_in_place_keeps_the_recovery_code(
    alice,
    acme,
    alice_2fa,  # noqa: F811
    owner,  # noqa: F811
):
    before = unused(alice)
    response = owner.patch(
        SECURITY, {"require_two_factor": False, "code": alice_2fa[1][1]}, format="json"
    )
    assert response.status_code == 200, response.content
    assert unused(alice) == before


def test_a_rule_change_that_fails_to_save_keeps_the_recovery_code(
    alice,
    acme,
    alice_2fa,  # noqa: F811
    owner,  # noqa: F811
    monkeypatch,
):
    from tenancy.models import Tenant

    def broken(self, *args, **kwargs):
        raise RuntimeError("database blip")

    before = unused(alice)
    monkeypatch.setattr(Tenant, "save", broken)
    owner.raise_request_exception = False
    response = owner.patch(
        SECURITY, {"require_two_factor": True, "code": alice_2fa[1][1]}, format="json"
    )
    assert response.status_code == 500
    assert unused(alice) == before


def test_new_recovery_codes_that_fail_keep_the_one_used_to_ask(
    alice,
    alice_2fa,  # noqa: F811
    owner,  # noqa: F811
    monkeypatch,
):
    from .conftest import PASSWORD

    def broken(user):
        raise RuntimeError("database blip")

    before = unused(alice)
    monkeypatch.setattr(two_factor, "new_recovery_codes", broken)
    owner.raise_request_exception = False
    response = owner.post(
        "/api/auth/2fa/recovery-codes/",
        {"password": PASSWORD, "code": alice_2fa[1][1]},
        format="json",
    )
    assert response.status_code == 500
    assert unused(alice) == before
