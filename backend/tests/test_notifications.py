"""The in-app inbox."""

from datetime import timedelta

import pytest
from django.utils import timezone

from accounts.emails import mark_verified
from notifications.models import Notification
from notifications.tasks import prune_notifications
from tenancy.models import Membership

from .conftest import _user

INBOX = "/api/me/notifications/"
UNREAD = "/api/me/notifications/unread/"
READ = "/api/me/notifications/read/"


@pytest.fixture
def dave(acme):
    user = _user("dave", a=(acme, Membership.Role.MEMBER))
    mark_verified(user)
    return user


@pytest.fixture
def owner(alice, client_for):
    return client_for("alice", "acme")


@pytest.fixture
def daves(dave, client_for):
    return client_for("dave", "acme")


def project(owner, name="Apollo"):
    return owner.post("/api/projects/", {"name": name}, format="json").json()["id"]


@pytest.mark.django_db
class TestWhatArrives:
    def test_a_mention(self, owner, daves, dave):
        pk = project(owner)
        owner.post(f"/api/projects/{pk}/comments/", {"body": "@dave " + "x" * 200}, format="json")
        (item,) = daves.get(INBOX).json()["results"]
        assert item["kind"] == "mention"
        assert item["actor"] == "alice"
        assert item["tenant"] == {"slug": "acme", "name": "Acme"}
        assert item["data"]["project"] == pk
        assert item["data"]["project_name"] == "Apollo"
        assert item["data"]["excerpt"].endswith("…")
        assert len(item["data"]["excerpt"]) == 141
        assert item["read"] is False

    def test_a_mention_even_with_mails_off(self, owner, daves, dave):
        daves.patch("/api/auth/preferences/", {"mentions": False}, format="json")
        pk = project(owner)
        owner.post(f"/api/projects/{pk}/comments/", {"body": "@dave"}, format="json")
        assert daves.get(UNREAD).json() == {"unread": 1}

    def test_an_invitation_to_an_account(self, owner, bob, client_for):
        owner.post("/api/invitations/", {"user": "bob", "role": "admin"}, format="json")
        (item,) = client_for("bob", "globex").get(INBOX).json()["results"]
        assert item["kind"] == "invitation"
        assert item["tenant"]["slug"] == "acme"  # Not a member yet, still shown.
        assert item["data"]["role"] == "admin"

    def test_no_invitation_notice_when_nobody_matches(self, owner):
        owner.post("/api/invitations/", {"user": "ghost@example.com"}, format="json")
        assert not Notification.objects.exists()

    def test_a_role_change(self, owner, daves, dave):
        member = Membership.objects.get(user=dave)
        owner.patch(f"/api/members/{member.pk}/", {"role": "admin"}, format="json")
        (item,) = daves.get(INBOX).json()["results"]
        assert item["kind"] == "role_changed"
        assert item["data"] == {"from": "member", "to": "admin"}


@pytest.mark.django_db
class TestReading:
    def test_newest_first_by_cursor_and_only_mine(self, owner, daves, dave, alice):
        Notification.objects.bulk_create(
            [Notification(user=dave, kind="mention", data={"n": n}) for n in range(3)]
            + [Notification(user=alice, kind="mention")]
        )
        first = daves.get(INBOX, {"page_size": 2}).json()
        assert [i["data"]["n"] for i in first["results"]] == [2, 1]
        assert [i["data"]["n"] for i in daves.get(first["next"]).json()["results"]] == [0]
        assert daves.get(INBOX, {"page": 2}).status_code == 400

    def test_marks_some_or_all_read(self, daves, dave, alice):
        rows = Notification.objects.bulk_create(
            [Notification(user=dave, kind="mention") for _ in range(3)]
        )
        other = Notification.objects.create(user=alice, kind="mention")
        assert daves.get(UNREAD).json() == {"unread": 3}
        response = daves.post(READ, {"ids": [rows[0].pk, other.pk]}, format="json")
        assert response.json() == {"unread": 2}
        assert Notification.objects.get(pk=other.pk).read_at is None  # Not mine to mark.
        assert daves.post(READ, {}, format="json").json() == {"unread": 0}
        assert all(i["read"] for i in daves.get(INBOX).json()["results"])

    def test_hides_a_tenant_they_left(self, owner, daves, dave, acme):
        pk = project(owner)
        owner.post(f"/api/projects/{pk}/comments/", {"body": "@dave"}, format="json")
        Membership.objects.filter(user=dave).delete()
        owner.post("/api/invitations/", {"user": "dave"}, format="json")  # Asked back in.
        from rest_framework.test import APIClient

        from .conftest import PASSWORD

        session = APIClient()
        tokens = session.post(
            "/api/auth/login/", {"username": "dave", "password": PASSWORD}, format="json"
        ).json()
        session.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")
        kinds = [i["kind"] for i in session.get(INBOX).json()["results"]]
        assert kinds == ["invitation"]  # The mention from a tenant they left is gone.

    def test_needs_a_session(self, api, owner):
        assert api.get(INBOX).status_code == 401
        from .test_api_keys import make_key, with_key

        key = make_key(owner)["key"]
        assert with_key(key).get(INBOX).status_code == 403

    def test_ids_must_be_ids(self, daves):
        assert daves.post(READ, {"ids": ["x"]}, format="json").status_code == 400
        assert daves.post(READ, {"ids": list(range(1, 202))}, format="json").status_code == 400


@pytest.mark.django_db
def test_old_ones_are_pruned(dave, settings):
    settings.NOTIFICATION_RETENTION_DAYS = 90
    old, new = Notification.objects.bulk_create(
        [Notification(user=dave, kind="mention"), Notification(user=dave, kind="mention")]
    )
    Notification.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=91))
    assert prune_notifications() == 1
    assert list(Notification.objects.values_list("pk", flat=True)) == [new.pk]


@pytest.mark.django_db
class TestLinesFollowWhatTheyAreAbout:
    def mention(self, owner, pk, body="@dave look"):
        return owner.post(f"/api/projects/{pk}/comments/", {"body": body}, format="json").json()

    def test_show_the_project_and_comment_as_they_are_now(self, owner, daves, dave):
        pk = project(owner)
        comment = self.mention(owner, pk)
        owner.patch(f"/api/projects/{pk}/", {"name": "Apollo 2"}, format="json")
        owner.patch(
            f"/api/projects/{pk}/comments/{comment['id']}/",
            {"body": "@dave look again"},
            format="json",
        )
        (item,) = daves.get(INBOX).json()["results"]
        assert item["data"] == {
            "project": pk,
            "project_name": "Apollo 2",
            "excerpt": "@dave look again",
        }

    def test_a_deleted_comment_takes_its_line(self, owner, daves, dave):
        pk = project(owner)
        comment = self.mention(owner, pk, "@dave something regrettable")
        owner.delete(f"/api/projects/{pk}/comments/{comment['id']}/")
        assert daves.get(INBOX).json()["results"] == []
        assert not Notification.objects.exists()

    def test_an_edit_that_drops_someone_drops_their_line(self, owner, daves, dave):
        pk = project(owner)
        comment = self.mention(owner, pk)
        owner.patch(
            f"/api/projects/{pk}/comments/{comment['id']}/", {"body": "never mind"}, format="json"
        )
        assert daves.get(UNREAD).json() == {"unread": 0}

    def test_hidden_while_the_project_is_in_the_trash(self, owner, daves, dave):
        pk = project(owner)
        self.mention(owner, pk)
        owner.delete(f"/api/projects/{pk}/")
        assert daves.get(UNREAD).json() == {"unread": 0}
        owner.post(f"/api/projects/{pk}/restore/")
        assert daves.get(UNREAD).json() == {"unread": 1}

    def test_a_withdrawn_or_replaced_invitation_takes_its_line(self, owner, bob, client_for):
        bobs = client_for("bob", "globex")
        owner.post("/api/invitations/", {"user": "bob"}, format="json")
        owner.post("/api/invitations/", {"user": "bob", "role": "admin"}, format="json")
        (item,) = bobs.get(INBOX).json()["results"]
        assert item["data"]["role"] == "admin"  # The first one was replaced.
        invitation = owner.get("/api/invitations/").json()[0]
        owner.delete(f"/api/invitations/{invitation['id']}/")
        assert bobs.get(INBOX).json()["results"] == []

    def test_a_declined_or_expired_invitation_hides(self, owner, bob, client_for, acme):
        from tenancy.models import Invitation

        bobs = client_for("bob", "globex")
        owner.post("/api/invitations/", {"user": "bob"}, format="json")
        invitation = Invitation.all_tenants.get(tenant=acme)
        Invitation.all_tenants.filter(pk=invitation.pk).update(
            expires_at=timezone.now() - timedelta(minutes=1)
        )
        assert bobs.get(UNREAD).json() == {"unread": 0}
        Invitation.all_tenants.filter(pk=invitation.pk).update(
            expires_at=timezone.now() + timedelta(days=1), declined_at=timezone.now()
        )
        assert bobs.get(UNREAD).json() == {"unread": 0}

    def test_a_closed_tenant_hides_its_invitation(self, owner, bob, client_for, acme):
        bobs = client_for("bob", "globex")
        owner.post("/api/invitations/", {"user": "bob"}, format="json")
        acme.is_active = False
        acme.save()
        assert bobs.get(UNREAD).json() == {"unread": 0}


@pytest.mark.django_db
def test_only_the_unread_ones(owner, daves, dave):
    pk = project(owner)
    for word in ("one", "two", "three"):
        owner.post(f"/api/projects/{pk}/comments/", {"body": f"@dave {word}"}, format="json")
    first = daves.get(INBOX).json()["results"][-1]["id"]
    daves.post(READ, {"ids": [first]}, format="json")
    unread = daves.get(f"{INBOX}?unread=true").json()["results"]
    assert len(unread) == 2 and first not in {item["id"] for item in unread}
    assert all(item["read"] is False for item in unread)
    assert len(daves.get(f"{INBOX}?unread=false").json()["results"]) == 3
