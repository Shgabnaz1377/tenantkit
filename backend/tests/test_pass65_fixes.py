"""Fixes from the 65th bug-hunt pass (backend)."""

import pytest
from django.contrib.auth import get_user_model

from projects.models import Project
from tenancy.context import tenant_context
from tenancy.models import Membership

from .conftest import _user

PROJECTS = "/api/projects/"

pytestmark = pytest.mark.django_db


def test_only_mine_never_mixes_look_alike_older_names(alice, acme, client_for):
    # From before sign-up refused names that differ only in case.
    upper = _user("Max", a=(acme, Membership.Role.MEMBER))
    lower = get_user_model().objects.create_user(username="max", email="m2@example.com")
    Membership.objects.create(user=lower, tenant=acme, role=Membership.Role.MEMBER)
    with tenant_context(acme):
        Project.objects.create(name="Uppers", owner=upper)
        Project.objects.create(name="Lowers", owner=lower)
        Project.objects.create(name="Alices", owner=alice)
    session = client_for("alice", "acme")

    def names(owner):
        response = session.get(PROJECTS, {"owner": owner})
        assert response.status_code == 200, response.content
        return [p["name"] for p in response.json()["results"]]

    assert names("max") == ["Lowers"]
    assert names("Max") == ["Uppers"]
    assert names("MAX") == []  # Never a guess between them.
    assert names("ALICE") == ["Alices"]  # One account: any case finds it.
    assert names("nobody") == []
