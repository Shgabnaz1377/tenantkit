"""Fixes from the 70th bug-hunt pass (backend)."""

import pytest
from django.contrib import admin
from django.contrib.messages.storage.fallback import FallbackStorage
from django.test import RequestFactory
from rest_framework.exceptions import PermissionDenied

from audit.models import AuditEvent
from tenancy.lifecycle import close_tenant
from tenancy.models import Membership, Tenant

from .conftest import _user

pytestmark = pytest.mark.django_db


def test_an_owner_demoted_meanwhile_cant_close_the_tenant(alice, acme):
    loaded = Membership.objects.get(user=alice, tenant=acme)  # When the request began.
    Membership.objects.filter(pk=loaded.pk).update(role=Membership.Role.MEMBER)
    with pytest.raises(PermissionDenied):
        close_tenant(loaded)
    assert Tenant.objects.get(pk=acme.pk).is_active
    assert not AuditEvent.all_tenants.filter(action="tenant.closed").exists()


def test_the_admin_warns_when_a_reopened_tenant_has_no_owner(acme, admin_user):
    _user("bob", a=(acme, Membership.Role.MEMBER))
    Membership.objects.filter(tenant=acme, role=Membership.Role.OWNER).delete()
    model_admin = admin.site._registry[Tenant]
    request = RequestFactory().post("/")
    request.user = admin_user
    request.session = {}
    request._messages = FallbackStorage(request)
    form = model_admin.get_form(request, acme)(instance=acme)
    form.save_m2m = lambda: None  # As after form.save(commit=False).
    model_admin.save_related(request, form, [], True)
    assert any("has no owner" in str(m) for m in request._messages)
