"""Fixes from the 74th bug-hunt pass (backend)."""

from datetime import timedelta

import pytest
from django.contrib import admin
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from tenancy import members
from tenancy.lifecycle import close_tenant
from tenancy.models import Membership, Tenant
from tenancy.tasks import onboard_stragglers, onboard_tenant

from .conftest import _user

pytestmark = pytest.mark.django_db
Role = Membership.Role


def test_a_page_opened_before_the_tenant_was_closed_cant_reopen_it(alice, acme, rf, admin_user):
    model_admin = admin.site._registry[Tenant]
    request = rf.post("/")
    request.user = admin_user
    page = model_admin.get_form(request, acme)(instance=acme)  # Rendered while active.
    shown = {name: page[name].value() for name in page.fields}
    close_tenant(Membership.objects.get(user=alice, tenant=acme))  # Meanwhile.
    fresh = Tenant.objects.get(pk=acme.pk)
    Form = model_admin.get_form(request, fresh)
    form = Form(
        data={**{k: v for k, v in shown.items() if v is not None}, "name": "Acme Inc"},
        instance=fresh,
    )
    assert not form.is_valid()
    assert "since this page was opened" in str(form.errors)
    acme.refresh_from_db()
    assert not acme.is_active and acme.closed_at is not None


def test_onboarding_is_retried_only_for_live_recent_tenants(
    acme, django_capture_on_commit_callbacks
):
    long_ago = timezone.now() - timedelta(hours=1)
    closed = Tenant.objects.create(slug="closed", name="Closed")
    old = Tenant.objects.create(slug="old", name="Old")
    Tenant.objects.filter(pk=closed.pk).update(
        onboarded_at=None, created_at=long_ago, is_active=False, closed_at=long_ago
    )
    Tenant.objects.filter(pk=old.pk).update(
        onboarded_at=None, created_at=timezone.now() - timedelta(days=3)
    )
    with django_capture_on_commit_callbacks(execute=False):
        assert onboard_stragglers() == 0


def test_onboarding_a_tenant_purged_meanwhile_is_done(acme):
    assert onboard_tenant.run(10**9)["status"] == "gone"


@pytest.mark.skipif(connection.vendor != "postgresql", reason="SQLite has no row locks")
def test_owner_checks_lock_memberships_not_the_owners_accounts(alice, acme):
    _user("bob", a=(acme, Role.OWNER))
    mine = Membership.objects.get(user=alice, tenant=acme)
    with CaptureQueriesContext(connection) as queries:
        members.change_role(mine, mine, Role.MEMBER)
    locking = [q["sql"] for q in queries if "FOR UPDATE" in q["sql"] and "auth_user" in q["sql"]]
    assert locking and all('FOR UPDATE OF "tenancy_membership"' in sql for sql in locking)
