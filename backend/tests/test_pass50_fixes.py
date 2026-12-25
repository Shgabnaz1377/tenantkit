"""Fixes from the 50th bug-hunt pass (backend)."""

import threading

import pytest
from django.db import connection, transaction
from django.utils import timezone

from tenancy.models import Tenant
from webhooks.dispatch import due_deliveries
from webhooks.models import Delivery, Endpoint


@pytest.mark.django_db(transaction=True)
@pytest.mark.skipif(connection.vendor != "postgresql", reason="SQLite has no row locks")
def test_the_retry_sweep_finds_deliveries_while_their_tenant_is_locked(acme):
    endpoint = Endpoint.all_tenants.create(tenant=acme, url="https://hooks.example.com/x")
    delivery = Delivery.all_tenants.create(
        tenant=acme,
        endpoint=endpoint,
        event_type="project.created",
        payload={},
        next_attempt_at=timezone.now(),
    )
    found = []

    def sweep():
        try:
            found.extend(due_deliveries()[0])
        finally:
            connection.close()

    # As a long import holds it (lock_tenant).
    with transaction.atomic():
        Tenant.objects.select_for_update().get(pk=acme.pk)
        thread = threading.Thread(target=sweep)
        thread.start()
        thread.join(timeout=30)
    assert found == [delivery.pk]
