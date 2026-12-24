"""Fixes from a bug hunt in tenancy: invitations, seats, links, tenants."""

import pytest
from django.db import IntegrityError
from django.utils import timezone

from audit.models import AuditEvent
from tenancy.models import Invitation, Membership

from .test_invite_links import make_link, newcomer, signed_in, token_of

INVITES = "/api/invitations/"
PLANS = {"tiny": {"label": "Tiny", "limits": {"members": 3}}}


@pytest.fixture
def owner(alice, client_for):
    return client_for("alice", "acme")


@pytest.fixture
def admin(acme, client_for):
    user = newcomer("dana")
    Membership.objects.create(user=user, tenant=acme, role="admin")
    return user, client_for("dana", "acme")


@pytest.fixture
def tiny(settings, acme):
    settings.PLANS = {**settings.PLANS, **PLANS}
    acme.plan = "tiny"
    acme.save()


def invite(session, who, role="member"):
    response = session.post(INVITES, {"user": who, "role": role}, format="json")
    assert response.status_code == 201, response.content
    return response.json()


@pytest.mark.django_db
class TestInvitations:
    def test_an_admin_can_replace_an_expired_owner_invitation(self, owner, admin):
        newcomer("bob2")
        invite(owner, "bob2", role="owner")
        Invitation.all_tenants.update(expires_at=timezone.now())
        _, dana = admin
        assert dana.post(INVITES, {"user": "bob2"}, format="json").status_code == 201
        assert Invitation.all_tenants.get().role == "member"

    def test_but_not_a_pending_one(self, owner, admin):
        newcomer("bob2")
        invite(owner, "bob2", role="owner")
        _, dana = admin
        assert dana.post(INVITES, {"user": "bob2"}, format="json").status_code == 403

    def test_accepting_spends_their_other_invitations_here(self, owner, acme, login):
        carol = newcomer("carol", verified=True)
        invite(owner, "carol")
        invite(owner, "carol@example.com")
        assert Invitation.all_tenants.filter(invitee=carol).count() == 2
        session = signed_in(login, "carol")
        first = session.get("/api/me/invitations/").json()[0]
        assert session.post(f"/api/me/invitations/{first['id']}/accept/").status_code == 200
        assert not Invitation.all_tenants.filter(tenant=acme).exists()

    def test_removing_an_admin_withdraws_what_they_sent(self, owner, admin, acme):
        user, dana = admin
        newcomer("erin")
        invite(dana, "erin")
        membership = Membership.objects.get(tenant=acme, user=user)
        assert owner.delete(f"/api/members/{membership.pk}/").status_code == 204
        assert not Invitation.all_tenants.exists()
        event = AuditEvent.all_tenants.get(action="invitation.revoked")
        assert event.data == {"identifier": "erin", "role": "member", "member_left": True}

    def test_demoting_withdraws_what_they_may_no_longer_send(self, owner, admin, acme):
        user, dana = admin
        newcomer("erin"), newcomer("finn")
        invite(dana, "erin")
        membership = Membership.objects.get(tenant=acme, user=user)
        # Owner to admin keeps an admin's invitations; admin to member doesn't.
        response = owner.patch(f"/api/members/{membership.pk}/", {"role": "member"}, format="json")
        assert response.status_code == 200
        assert not Invitation.all_tenants.exists()

    def test_an_owner_made_admin_loses_only_owner_invitations(self, owner, acme, alice):
        second = newcomer("olga")
        Membership.objects.create(user=second, tenant=acme, role="owner")
        newcomer("erin"), newcomer("finn")
        invite(owner, "erin")
        invite(owner, "finn", role="owner")
        me = Membership.objects.get(tenant=acme, user=alice)
        response = owner.patch(f"/api/members/{me.pk}/", {"role": "admin"}, format="json")
        assert response.status_code == 200
        assert list(Invitation.all_tenants.values_list("identifier", flat=True)) == ["erin"]

    def test_inviting_twice_at_once_takes_the_tenant_lock(self, owner, monkeypatch):
        # Can't race two requests in one test; check that the lock is taken before
        # the earlier invitation is read (what keeps the second from inserting).
        from django.db.models.query import QuerySet

        order = []
        real_sfu = QuerySet.select_for_update

        def select_for_update(self, *args, **kwargs):
            order.append(f"lock {self.model.__name__}")
            return real_sfu(self, *args, **kwargs)

        real_first = QuerySet.first

        def first(self):
            if self.model is Invitation:
                order.append("read Invitation")
            return real_first(self)

        monkeypatch.setattr(QuerySet, "select_for_update", select_for_update)
        monkeypatch.setattr(QuerySet, "first", first)
        newcomer("erin")
        invite(owner, "erin")
        assert order.index("lock Tenant") < order.index("read Invitation")


@pytest.mark.django_db
class TestSeats:
    def test_joining_by_link_leaves_promised_seats_alone(self, owner, acme, tiny, login):
        # alice plus two pending invitations: 3 of 3.
        newcomer("erin"), newcomer("finn")
        invite(owner, "erin")
        invite(owner, "finn")
        token = token_of(make_link(owner))
        newcomer("nina")
        response = signed_in(login, "nina").post(f"/api/join/{token}/")
        assert response.status_code == 403 and response.json()["code"] == "plan_limit"

    def test_but_someone_invited_can_still_join_by_link(self, owner, acme, tiny, login):
        newcomer("erin"), newcomer("finn")
        invite(owner, "erin")
        invite(owner, "finn")
        token = token_of(make_link(owner))
        assert signed_in(login, "erin").post(f"/api/join/{token}/").status_code in (200, 201)
        assert not Invitation.all_tenants.filter(identifier="erin").exists()


@pytest.mark.django_db
def test_invitation_mail_with_a_line_break_in_the_tenant_name(owner, acme, mailoutbox):
    from accounts.emails import mark_verified
    from tenancy.tasks import send_invitation_email

    acme.name = "Acme\nCorp"
    acme.save()
    erin = newcomer("erin")
    mark_verified(erin)
    invite(owner, "erin")
    mailoutbox.clear()
    assert send_invitation_email(Invitation.all_tenants.get().pk) is True
    assert "Acme Corp" in mailoutbox[0].subject


@pytest.mark.django_db
def test_a_tenant_slug_taken_meanwhile_is_a_400(alice, login, monkeypatch):
    import tenancy.views

    def taken(*args, **kwargs):
        raise IntegrityError("duplicate key value violates unique constraint")

    monkeypatch.setattr(tenancy.views, "create_tenant", taken)
    session = signed_in(login, "alice")
    response = session.post("/api/tenants/", {"slug": "newco", "name": "New"}, format="json")
    assert response.status_code == 400
    assert "slug" in response.json()
