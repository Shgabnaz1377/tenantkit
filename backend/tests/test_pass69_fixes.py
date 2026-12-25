"""Fixes from the 69th bug-hunt pass (backend)."""

import pytest

from accounts import two_factor
from accounts.models import TwoFactor
from audit.models import AuditEvent
from projects.models import Comment, Project
from projects.views import CommentViewSet
from tenancy.lifecycle import close_tenant
from tenancy.models import Membership

from .test_mentions import PROJECTS

pytestmark = pytest.mark.django_db


def test_closing_a_tenant_twice_at_once_logs_it_once(alice, acme):
    owner = Membership.objects.get(user=alice, tenant=acme)
    close_tenant(owner)
    close_tenant(owner)  # The second of two at once: it finds it closed.
    assert AuditEvent.all_tenants.filter(action="tenant.closed").count() == 1


def test_starting_two_factor_setup_twice_at_once_isnt_a_server_error(alice, monkeypatch):
    real = TwoFactor.objects.select_for_update
    calls = []

    def created_meanwhile(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            # The other request's setup lands just after this one found none.
            TwoFactor.objects.create(user=alice, secret=two_factor.new_secret())
            return TwoFactor.objects.none()
        return real(*args, **kwargs)

    monkeypatch.setattr(TwoFactor.objects, "select_for_update", created_meanwhile)
    started = two_factor.begin_setup(alice)
    assert TwoFactor.objects.get(user=alice).secret == started["secret"]


def test_a_comment_on_a_project_trashed_meanwhile_is_a_404(alice, client_for, monkeypatch):
    owner = client_for("alice", "acme")
    project = owner.post(PROJECTS, {"name": "Apollo"}, format="json").json()["id"]
    real = CommentViewSet.project

    def trashed_meanwhile(self):
        found = real(self)
        Project.all_tenants.filter(pk=found.pk).update(deleted_at="2026-01-01T00:00Z")
        return found

    monkeypatch.setattr(CommentViewSet, "project", trashed_meanwhile)
    response = owner.post(f"{PROJECTS}{project}/comments/", {"body": "Hi"}, format="json")
    assert response.status_code == 404
    assert not Comment.all_tenants.exists()
