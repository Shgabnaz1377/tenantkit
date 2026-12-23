"""Idempotency-Key: a retried create gets the first answer, not a duplicate."""

from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.utils import timezone
from rest_framework.exceptions import APIException
from rest_framework.test import APIClient

from audit.models import AuditEvent
from idempotency.mixins import request_hash
from idempotency.models import IdempotencyKey
from idempotency.tasks import prune_idempotency_keys
from projects.models import Project
from projects.views import ProjectViewSet
from tenancy.models import Membership

PROJECTS = "/api/projects/"


@pytest.fixture
def owner(alice, client_for):
    return client_for("alice", "acme")


def post(client, body, key="k-1", path=PROJECTS):
    return client.post(path, body, format="json", HTTP_IDEMPOTENCY_KEY=key)


@pytest.mark.django_db
class TestReplay:
    def test_a_retry_gets_the_first_answer(self, owner, acme):
        first = post(owner, {"name": "Apollo"})
        again = post(owner, {"name": "Apollo"})
        assert first.status_code == again.status_code == 201
        assert again.json() == first.json()
        assert again["Idempotent-Replayed"] == "true" and "Idempotent-Replayed" not in first
        assert again["ETag"] == first["ETag"]
        assert Project.all_tenants.filter(tenant=acme).count() == 1
        assert AuditEvent.all_tenants.filter(action="project.created").count() == 1

    def test_the_body_is_compared_by_meaning_not_bytes(self, owner):
        assert post(owner, {"name": "Apollo", "description": ""}).status_code == 201
        again = owner.post(
            PROJECTS,
            '{ "description": "",   "name": "Apollo" }',
            content_type="application/json",
            HTTP_IDEMPOTENCY_KEY="k-1",
        )
        assert again["Idempotent-Replayed"] == "true"

    def test_client_errors_are_kept_too(self, owner):
        first = post(owner, {"name": ""})
        assert first.status_code == 400
        again = post(owner, {"name": ""})
        assert again.status_code == 400 and again["Idempotent-Replayed"] == "true"

    def test_restore_takes_it_too(self, owner):
        pk = owner.post(PROJECTS, {"name": "Apollo"}, format="json").json()["id"]
        owner.delete(f"{PROJECTS}{pk}/")
        restore = f"{PROJECTS}{pk}/restore/"
        assert post(owner, {}, path=restore).status_code == 200
        again = post(owner, {}, path=restore)
        assert again.status_code == 200 and again["Idempotent-Replayed"] == "true"

    def test_without_the_header_nothing_is_kept(self, owner):
        owner.post(PROJECTS, {"name": "Apollo"}, format="json")
        owner.patch(f"{PROJECTS}1/", {"name": "x"}, format="json", HTTP_IDEMPOTENCY_KEY="k")
        assert not IdempotencyKey.all_tenants.exists()


@pytest.mark.django_db
class TestMisuse:
    def test_the_same_key_for_another_request(self, owner):
        post(owner, {"name": "Apollo"})
        response = post(owner, {"name": "Zeus"})
        assert response.status_code == 422
        assert response.json()["code"] == "idempotency_key_reused"
        assert not Project.all_tenants.filter(name="Zeus").exists()

    def test_while_the_first_is_still_running(self, owner, alice, acme):
        """A claim with no answer yet: what the first try leaves while it runs."""
        IdempotencyKey.all_tenants.create(
            tenant=acme,
            principal=f"user:{alice.pk}",
            key="k-1",
            method="POST",
            path=PROJECTS,
            request_hash=request_hash(SimpleNamespace(data={"name": "Apollo"})),
        )
        response = post(owner, {"name": "Apollo"})
        assert response.status_code == 409
        assert response.json()["code"] == "idempotency_key_in_use"

    def test_an_abandoned_claim_is_taken_over_after_its_lease(self, owner, alice, acme, settings):
        settings.IDEMPOTENCY_LEASE_SECONDS = 300
        claim = IdempotencyKey.all_tenants.create(
            tenant=acme,
            principal=f"user:{alice.pk}",
            key="k-1",
            method="POST",
            path=PROJECTS,
            request_hash=request_hash(SimpleNamespace(data={"name": "Apollo"})),
        )
        IdempotencyKey.all_tenants.filter(pk=claim.pk).update(
            created_at=timezone.now() - timedelta(seconds=301)
        )
        response = post(owner, {"name": "Apollo"})
        assert response.status_code == 201 and "Idempotent-Replayed" not in response

    def test_a_short_ttl_never_cuts_a_running_claim(self, owner, alice, acme, settings):
        settings.IDEMPOTENCY_KEY_TTL_HOURS = 0
        settings.IDEMPOTENCY_LEASE_SECONDS = 300
        IdempotencyKey.all_tenants.create(
            tenant=acme,
            principal=f"user:{alice.pk}",
            key="k-1",
            method="POST",
            path=PROJECTS,
            request_hash=request_hash(SimpleNamespace(data={"name": "Apollo"})),
        )
        assert post(owner, {"name": "Apollo"}).status_code == 409
        assert prune_idempotency_keys() == 0

    @pytest.mark.parametrize("key", ["", "has space", "x" * 256, "naïve"])
    def test_bad_keys(self, owner, key):
        response = post(owner, {"name": "Apollo"}, key=key)
        assert response.status_code == 400 and "Idempotency-Key" in response.json()
        assert not Project.all_tenants.exists()


@pytest.mark.django_db
class TestScope:
    def test_keys_are_per_sender(self, owner, bob, acme, client_for):
        Membership.objects.create(user=bob, tenant=acme, role="member")
        assert post(owner, {"name": "Apollo"}).status_code == 201
        theirs = post(client_for("bob", "acme"), {"name": "Zeus"})
        assert theirs.status_code == 201 and "Idempotent-Replayed" not in theirs

    def test_an_api_key_is_its_own_sender(self, owner):
        assert post(owner, {"name": "Apollo"}).status_code == 201
        body = owner.post("/api/api-keys/", {"name": "CI", "read_only": False}, format="json")
        api_key = APIClient()
        api_key.credentials(HTTP_AUTHORIZATION=f"Api-Key {body.json()['key']}")
        response = post(api_key, {"name": "Zeus"})
        assert response.status_code == 201 and response.json()["name"] == "Zeus"
        assert IdempotencyKey.all_tenants.filter(principal__startswith="api_key:").count() == 1

    def test_an_expired_key_runs_again(self, owner, settings):
        settings.IDEMPOTENCY_KEY_TTL_HOURS = 24
        post(owner, {"name": "Apollo"})
        owner.delete(f"{PROJECTS}{Project.all_tenants.get().pk}/")
        IdempotencyKey.all_tenants.update(created_at=timezone.now() - timedelta(hours=25))
        again = post(owner, {"name": "Apollo"})
        assert again.status_code == 201 and "Idempotent-Replayed" not in again
        assert Project.all_tenants.count() == 2


@pytest.mark.django_db
class TestFailures:
    def test_server_errors_are_not_kept(self, owner, monkeypatch):
        class Down(APIException):
            status_code = 503

        def broken(self, serializer):
            raise Down("Try later.")

        monkeypatch.setattr(ProjectViewSet, "perform_create", broken)
        assert post(owner, {"name": "Apollo"}).status_code == 503
        assert not IdempotencyKey.all_tenants.exists()

    def test_a_crash_frees_the_key(self, owner, monkeypatch):
        def crash(self, serializer):
            raise RuntimeError("boom")

        monkeypatch.setattr(ProjectViewSet, "perform_create", crash)
        with pytest.raises(RuntimeError):
            post(owner, {"name": "Apollo"})
        assert not IdempotencyKey.all_tenants.exists()


@pytest.mark.django_db
def test_prune_forgets_old_answers_and_dead_claims(owner, alice, acme, settings):
    settings.IDEMPOTENCY_KEY_TTL_HOURS = 24
    settings.IDEMPOTENCY_LEASE_SECONDS = 300
    post(owner, {"name": "Apollo"})
    post(owner, {"name": "Zeus"}, key="k-2")
    IdempotencyKey.all_tenants.filter(key="k-1").update(
        created_at=timezone.now() - timedelta(hours=25)
    )
    for key, age in (("dead", 301), ("running", 10)):
        claim = IdempotencyKey.all_tenants.create(
            tenant=acme, principal=f"user:{alice.pk}", key=key, method="POST", path="/"
        )
        IdempotencyKey.all_tenants.filter(pk=claim.pk).update(
            created_at=timezone.now() - timedelta(seconds=age)
        )
    assert prune_idempotency_keys() == 2
    assert sorted(IdempotencyKey.all_tenants.values_list("key", flat=True)) == ["k-2", "running"]
