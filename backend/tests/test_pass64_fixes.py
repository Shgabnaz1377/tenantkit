"""Fixes from the 64th bug-hunt pass (backend)."""

import threading
import time
from datetime import timedelta

import pytest
from django.db import connection, transaction
from django.utils import timezone

from apikeys.models import ApiKey
from apikeys.views import ApiKeyViewSet
from projects.models import Project
from projects.tasks import purge_trashed_projects
from tenancy.context import tenant_context
from webhooks.models import Endpoint
from webhooks.views import EndpointViewSet

from .test_api_keys import KEYS, make_key
from .test_webhooks import HOOKS, add


@pytest.fixture
def owner(alice, client_for):
    return client_for("alice", "acme")


@pytest.mark.django_db(transaction=True)
@pytest.mark.skipif(connection.vendor != "postgresql", reason="SQLite has no row locks")
def test_the_trash_purge_spares_a_project_restored_meanwhile(alice, acme):
    with tenant_context(acme):
        project = Project.objects.create(
            name="Apollo", owner=alice, deleted_at=timezone.now() - timedelta(days=400)
        )
    done = []

    def purge():
        try:
            done.append(purge_trashed_projects())
        finally:
            connection.close()

    with transaction.atomic():
        # A restore holds the row while the purge starts.
        Project.all_tenants.select_for_update().filter(pk=project.pk).update(deleted_at=None)
        thread = threading.Thread(target=purge)
        thread.start()
        time.sleep(0.5)
    thread.join(timeout=30)
    assert done == [{}]
    assert Project.all_tenants.filter(pk=project.pk).exists()


@pytest.mark.django_db
def test_rotating_the_secret_of_a_webhook_deleted_meanwhile_is_a_404(owner, monkeypatch):
    hook = add(owner)
    real = EndpointViewSet.get_object

    def deleted_meanwhile(self):
        endpoint = real(self)
        Endpoint.all_tenants.filter(pk=endpoint.pk).delete()
        return endpoint

    monkeypatch.setattr(EndpointViewSet, "get_object", deleted_meanwhile)
    response = owner.post(f"{HOOKS}{hook['id']}/rotate-secret/")
    assert response.status_code == 404


@pytest.mark.django_db
def test_renaming_a_key_revoked_meanwhile_is_a_404(owner, monkeypatch):
    key = make_key(owner)
    real = ApiKeyViewSet.get_object

    def revoked_meanwhile(self):
        api_key = real(self)
        ApiKey.all_tenants.filter(pk=api_key.pk).delete()
        return api_key

    monkeypatch.setattr(ApiKeyViewSet, "get_object", revoked_meanwhile)
    response = owner.patch(f"{KEYS}{key['id']}/", {"name": "Nightly"}, format="json")
    assert response.status_code == 404
