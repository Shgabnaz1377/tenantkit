"""Fixes from the 58th bug-hunt pass (backend)."""

import pytest

from webhooks.models import Endpoint
from webhooks.serializers import EndpointSerializer

from .test_webhooks import HOOKS, add, owner  # noqa: F401  (owner is a fixture)

pytestmark = pytest.mark.django_db


def test_an_edit_doesnt_turn_back_on_a_webhook_switched_off_meanwhile(
    owner,  # noqa: F811
    monkeypatch,
):
    hook = add(owner)
    real = EndpointSerializer.validate

    def meanwhile(self, attrs):
        # The dispatcher counts the 10th failure in a row and switches it off,
        # after the edit read the row and before it saves.
        Endpoint.all_tenants.filter(pk=hook["id"]).update(is_active=False, failure_streak=10)
        return real(self, attrs)

    monkeypatch.setattr(EndpointSerializer, "validate", meanwhile)
    response = owner.patch(f"{HOOKS}{hook['id']}/", {"description": "CI"}, format="json")
    assert response.status_code == 200, response.content
    endpoint = Endpoint.all_tenants.get(pk=hook["id"])
    assert (endpoint.description, endpoint.is_active, endpoint.failure_streak) == ("CI", False, 10)
