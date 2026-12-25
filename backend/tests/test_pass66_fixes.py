"""Fixes from the 66th bug-hunt pass (backend)."""

import threading
import time
from datetime import timedelta

import pytest
from django.db import connection, transaction
from django.utils import timezone
from rest_framework.exceptions import NotFound

from projects.models import Project
from tenancy import members
from tenancy.context import tenant_context
from tenancy.models import Invitation, Membership

from .test_invitations import URL, dave, invite  # noqa: F401 (fixture)

PROJECTS = "/api/projects/"


@pytest.mark.django_db(transaction=True)
@pytest.mark.skipif(connection.vendor != "postgresql", reason="SQLite has no row locks")
def test_an_invitation_withdrawn_meanwhile_cant_be_accepted(alice, dave, acme, client_for):  # noqa: F811
    sent = invite(client_for("alice", "acme"), "dave", role="admin")
    assert sent.status_code == 201, sent.content
    invitation = Invitation.all_tenants.get(tenant=acme, invitee=dave)
    outcome = []

    def accept():
        try:
            members.accept(dave, invitation.pk)
            outcome.append("joined")
        except NotFound:
            outcome.append("not found")
        finally:
            connection.close()

    with transaction.atomic():
        # A withdrawal holds the row while the acceptance starts.
        Invitation.all_tenants.select_for_update().filter(pk=invitation.pk).delete()
        thread = threading.Thread(target=accept)
        thread.start()
        time.sleep(0.5)
    thread.join(timeout=30)
    assert outcome == ["not found"]
    assert not Membership.objects.filter(user=dave, tenant=acme).exists()


@pytest.mark.django_db
def test_the_trash_pages_by_cursor_so_new_trash_doesnt_repeat_items(alice, acme, client_for):
    session = client_for("alice", "acme")
    now = timezone.now()
    with tenant_context(acme):
        for i in range(3):
            Project.objects.create(
                name=f"P{i}", owner=alice, deleted_at=now - timedelta(minutes=10 - i)
            )
    first = session.get(f"{PROJECTS}trash/", {"page_size": 2}).json()
    assert [p["name"] for p in first["results"]] == ["P2", "P1"]
    with tenant_context(acme):
        Project.objects.create(name="Newest", owner=alice, deleted_at=now)
    rest = session.get(first["next"]).json()
    assert [p["name"] for p in rest["results"]] == ["P0"]
    assert rest["next"] is None
