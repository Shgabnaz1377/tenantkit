"""Fixes from the 76th bug-hunt pass (backend)."""

import pytest
from django.utils import timezone

from projects.models import Project
from tenancy.models import Tenant
from tenancy.tasks import onboard_tenant

pytestmark = pytest.mark.django_db


def test_onboarding_a_tenant_closed_meanwhile_adds_no_welcome_project():
    tenant = Tenant.objects.create(slug="shut", name="Shut")
    Tenant.objects.filter(pk=tenant.pk).update(
        onboarded_at=None, is_active=False, closed_at=timezone.now()
    )
    assert onboard_tenant.run(tenant.pk)["status"] == "inactive"
    assert not Project.all_tenants.filter(tenant=tenant).exists()
