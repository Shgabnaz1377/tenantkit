"""Fixes from a bug hunt in webhooks and idempotency."""

from datetime import timedelta

import pytest
from django.utils import timezone

from idempotency.models import IdempotencyKey
from webhooks import dispatch, net, tasks
from webhooks.models import Delivery, Endpoint

from .test_webhooks import add


@pytest.fixture
def owner(alice, client_for):
    return client_for("alice", "acme")


@pytest.fixture
def down(monkeypatch):
    """Every send fails: nothing is recorded as succeeded."""
    calls = []

    def post(url, body, headers):
        calls.append(url)
        return net.Result(status=500, body="", error="", duration_ms=1)

    monkeypatch.setattr(net, "post", post)
    return calls


def pending(owner):
    hook = add(owner)
    endpoint = Endpoint.all_tenants.get(pk=hook["id"])
    Delivery.all_tenants.all().delete()  # Only this one.
    delivery = dispatch.create(endpoint, "ping", {"type": "ping"})
    return endpoint, delivery


@pytest.mark.django_db
class TestSweep:
    def test_a_queued_delivery_is_not_queued_again(self, owner, monkeypatch):
        _, delivery = pending(owner)
        queued = []
        monkeypatch.setattr(tasks.deliver_webhook, "delay", lambda *a: queued.append(a))
        assert tasks.retry_webhook_deliveries() == 1
        # Workers are behind: the next sweeps leave it in the queue.
        assert tasks.retry_webhook_deliveries() == 0
        assert tasks.retry_webhook_deliveries() == 0
        assert [q[0] for q in queued] == [delivery.pk]

    def test_the_queued_attempt_still_goes(self, owner, down):
        _, delivery = pending(owner)
        Delivery.all_tenants.update(next_attempt_at=timezone.now())
        assert tasks.retry_webhook_deliveries() == 1  # Eager: sent at once.
        delivery.refresh_from_db()
        assert delivery.attempts == 1 and len(down) == 1

    def test_a_lost_message_is_queued_again_after_the_hold(self, owner, monkeypatch):
        pending(owner)
        monkeypatch.setattr(tasks.deliver_webhook, "delay", lambda *a: None)  # Lost.
        assert tasks.retry_webhook_deliveries() == 1
        Delivery.all_tenants.update(next_attempt_at=timezone.now() - timedelta(seconds=1))
        assert tasks.retry_webhook_deliveries() == 1

    def test_an_old_hold_does_not_let_a_second_attempt_in(self, owner, down):
        _, delivery = pending(owner)
        hold = (timezone.now() + dispatch.QUEUED).isoformat()
        Delivery.all_tenants.update(next_attempt_at=timezone.now() + dispatch.LEASE)
        assert dispatch.attempt(delivery.pk, hold) is None  # Someone else's lease.
        assert down == []


@pytest.mark.django_db
class TestStaleAttempts:
    def test_turned_off_meanwhile_keeps_its_reason(self, owner, monkeypatch):
        endpoint, delivery = pending(owner)

        def post(url, body, headers):
            dispatch.stop_pending(endpoint, "The webhook was turned off.")
            return net.Result(status=500, body="", error="", duration_ms=1)

        monkeypatch.setattr(net, "post", post)
        dispatch.attempt(delivery.pk)
        delivery.refresh_from_db()
        assert delivery.status == "failed"
        assert delivery.error == "The webhook was turned off."
        assert delivery.next_attempt_at is None
        assert Endpoint.all_tenants.get(pk=endpoint.pk).failure_streak == 0

    def test_sent_again_meanwhile_is_not_overwritten(self, owner, monkeypatch):
        _, delivery = pending(owner)

        def post(url, body, headers):
            # An admin clicks "Send again" while this attempt is in flight.
            Delivery.all_tenants.filter(pk=delivery.pk).update(
                attempts=0, next_attempt_at=timezone.now()
            )
            return net.Result(status=500, body="", error="", duration_ms=1)

        monkeypatch.setattr(net, "post", post)
        dispatch.attempt(delivery.pk)
        delivery.refresh_from_db()
        assert delivery.attempts == 0 and delivery.error == ""
        assert delivery.next_attempt_at <= timezone.now()


@pytest.mark.django_db
def test_an_answer_whose_claim_is_gone_is_still_given(owner, monkeypatch):
    from projects.views import ProjectViewSet

    real = ProjectViewSet.perform_create

    def slow(self, serializer):
        real(self, serializer)
        # The request outlived its lease: a retry (or the prune) took the claim.
        IdempotencyKey.all_tenants.all().delete()

    monkeypatch.setattr(ProjectViewSet, "perform_create", slow)
    response = owner.post(
        "/api/projects/", {"name": "Slow"}, format="json", HTTP_IDEMPOTENCY_KEY="k-1"
    )
    assert response.status_code == 201
