"""Due dates on projects: set, flagged when overdue, filtered, and reminded of."""

from datetime import timedelta

import pytest
from django.utils import timezone

from notifications.models import Notification
from projects.models import Project
from projects.tasks import remind_due_projects
from tenancy.models import Membership

PROJECTS = "/api/projects/"
INBOX = "/api/me/notifications/"


def day(offset: int) -> str:
    return (timezone.localdate() + timedelta(days=offset)).isoformat()


@pytest.fixture
def owner(alice, client_for):
    return client_for("alice", "acme")


def make(session, name, due=None, status="active"):
    body = {"name": name, "status": status}
    if due is not None:
        body["due_on"] = due
    response = session.post(PROJECTS, body, format="json")
    assert response.status_code == 201, response.content
    return response.json()


@pytest.mark.django_db
class TestDueDate:
    def test_set_change_and_clear(self, owner):
        project = make(owner, "Apollo", day(3))
        assert project["due_on"] == day(3)
        assert project["is_overdue"] is False
        url = f"{PROJECTS}{project['id']}/"
        assert owner.patch(url, {"due_on": day(5)}, format="json").json()["due_on"] == day(5)
        assert owner.patch(url, {"due_on": None}, format="json").json()["due_on"] is None

    def test_not_a_date_is_400(self, owner):
        response = owner.post(PROJECTS, {"name": "A", "due_on": "soon"}, format="json")
        assert response.status_code == 400
        assert "due_on" in response.json()

    def test_overdue_only_while_active(self, owner):
        late = make(owner, "Late", day(-1))
        assert late["is_overdue"] is True
        assert make(owner, "Today", day(0))["is_overdue"] is False
        assert make(owner, "Done late", day(-1), status="done")["is_overdue"] is False
        assert make(owner, "No date")["is_overdue"] is False

    def test_filters_and_sorting(self, owner):
        make(owner, "Late", day(-2))
        make(owner, "Today", day(0))
        make(owner, "Next week", day(6))
        make(owner, "Later", day(7))
        make(owner, "Done late", day(-2), status="done")
        make(owner, "No date")

        def names(query):
            return [p["name"] for p in owner.get(f"{PROJECTS}?{query}").json()["results"]]

        assert names("due=overdue") == ["Late"]
        assert sorted(names("due=soon")) == ["Next week", "Today"]
        assert names("due=soon&ordering=due_on") == ["Today", "Next week"]
        assert len(names("due=nonsense")) == 6  # Ignored, like an unknown status.

    def test_sorting_by_date_pages_reliably(self, owner, settings):
        for i in range(5):
            make(owner, f"Undated {i}")
        make(owner, "Soon", day(1))
        make(owner, "Sooner", day(0))

        def names(query):
            return [p["name"] for p in owner.get(f"{PROJECTS}?{query}").json()["results"]]

        # Dated first, in date order; the undated last, ties by newest first.
        expected = ["Sooner", "Soon", *(f"Undated {i}" for i in reversed(range(5)))]
        assert names("ordering=due_on") == expected
        assert names("ordering=-due_on")[:2] == ["Soon", "Sooner"]
        assert names("ordering=-due_on")[2:] == expected[2:]

    def test_in_the_tenant_export(self, owner, acme):
        make(owner, "Apollo", day(3))
        from tenancy.export import export_tenant

        (row,) = export_tenant(acme)["projects"]
        assert row["due_on"] == day(3)


@pytest.mark.django_db
class TestReminders:
    def inbox(self, session):
        return [n for n in session.get(INBOX).json()["results"] if n["kind"] == "project_due"]

    def test_the_owner_hears_the_day_before_and_not_twice(self, owner):
        make(owner, "Apollo", day(1))
        make(owner, "Gemini", day(0))
        make(owner, "Later", day(2))
        make(owner, "Late", day(-1))  # Already overdue: the list shows it instead.
        assert remind_due_projects() == 2
        assert remind_due_projects() == 0
        items = self.inbox(owner)
        assert sorted(i["data"]["project_name"] for i in items) == ["Apollo", "Gemini"]
        (apollo,) = [i for i in items if i["data"]["project_name"] == "Apollo"]
        assert apollo["tenant"]["slug"] == "acme"
        assert apollo["actor"] in ("", None)
        assert apollo["data"]["due_on"] == day(1)
        assert apollo["data"]["is_overdue"] is False

    def test_moving_the_date_reminds_again(self, owner):
        project = make(owner, "Apollo", day(1))
        remind_due_projects()
        owner.patch(f"{PROJECTS}{project['id']}/", {"due_on": day(0)}, format="json")
        assert remind_due_projects() == 1

    def test_not_for_done_trashed_or_ownerless_projects(self, owner, alice):
        make(owner, "Done", day(1), status="done")
        trashed = make(owner, "Trashed", day(1))
        owner.delete(f"{PROJECTS}{trashed['id']}/")
        make(owner, "Orphan", day(1))
        Project.all_tenants.filter(name="Orphan").update(owner=None)
        assert remind_due_projects() == 0

    def test_not_to_an_owner_who_left_or_a_closed_tenant(self, owner, alice, acme, globex):
        make(owner, "Apollo", day(1))
        Membership.objects.filter(user=alice, tenant=acme).delete()
        assert remind_due_projects() == 0
        # Marked anyway: rejoining the same day doesn't bring a late reminder.
        assert Project.all_tenants.get(name="Apollo").reminded_for is not None

    def test_a_closed_tenant_gets_none(self, owner, acme):
        make(owner, "Apollo", day(1))
        acme.is_active = False
        acme.save(update_fields=["is_active"])
        assert remind_due_projects() == 0

    def test_the_line_follows_the_project(self, owner):
        project = make(owner, "Apollo", day(1))
        remind_due_projects()
        url = f"{PROJECTS}{project['id']}/"
        owner.patch(url, {"name": "Apollo 2"}, format="json")
        (item,) = self.inbox(owner)
        assert item["data"]["project_name"] == "Apollo 2"
        owner.patch(url, {"status": "done"}, format="json")
        assert self.inbox(owner) == []  # Done: nothing to remind of.
        owner.patch(url, {"status": "active"}, format="json")
        assert len(self.inbox(owner)) == 1
        owner.delete(url)
        assert self.inbox(owner) == []
        assert Notification.objects.filter(kind="project_due").count() == 1  # Hidden, kept.


@pytest.mark.django_db
class TestReminderMail:
    @pytest.fixture
    def remind(self, django_capture_on_commit_callbacks):
        def run():
            with django_capture_on_commit_callbacks(execute=True):
                return remind_due_projects()

        return run

    @pytest.fixture
    def verified(self, alice):
        from accounts.emails import mark_verified

        mark_verified(alice)
        return alice

    def test_one_mail_listing_what_is_due(self, remind, owner, verified, mailoutbox):
        make(owner, "Gemini", day(1))
        make(owner, "Apollo", day(0))
        make(owner, "Later", day(3))
        remind()
        (mail,) = mailoutbox
        assert mail.to == ["alice@example.com"]
        assert mail.subject == "2 of your projects are due soon"
        body = mail.body
        assert body.index("Apollo (Acme") < body.index("Gemini (Acme")  # Soonest first.
        assert "due today" in body and "due tomorrow" in body
        assert "Later" not in body
        assert "/projects?tenant=acme&due=soon" in body
        assert "/unsubscribe?token=" in body
        assert mail.extra_headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"

    def test_one_project_names_it(self, remind, owner, verified, mailoutbox):
        make(owner, "Apollo", day(1))
        remind()
        assert mailoutbox[0].subject == "Apollo is due tomorrow"

    def test_once_per_date(self, remind, owner, verified, mailoutbox):
        make(owner, "Apollo", day(1))
        remind()
        remind()
        assert len(mailoutbox) == 1

    def test_not_to_an_unconfirmed_address(self, remind, owner, alice, mailoutbox):
        make(owner, "Apollo", day(1))
        assert remind() == 1  # The in-app line still comes.
        assert mailoutbox == []

    def test_not_when_turned_off_but_the_line_still_comes(
        self, remind, owner, verified, mailoutbox
    ):
        prefs = owner.patch(
            "/api/auth/preferences/", {"due_reminders": False}, format="json"
        ).json()
        assert prefs == {"mentions": True, "due_reminders": False}
        make(owner, "Apollo", day(1))
        assert remind() == 1
        assert mailoutbox == []

    def test_its_unsubscribe_link_turns_off_only_these(
        self, remind, owner, verified, mailoutbox, api
    ):
        from urllib.parse import parse_qs, urlsplit

        make(owner, "Apollo", day(1))
        remind()
        url = urlsplit(mailoutbox[0].extra_headers["List-Unsubscribe"][1:-1])
        token = parse_qs(url.query)["token"][0]
        response = api.post("/api/auth/unsubscribe/", {"token": token}, format="json")
        assert response.json() == {"kind": "due_reminders"}
        prefs = owner.get("/api/auth/preferences/").json()
        assert prefs == {"mentions": True, "due_reminders": False}

    def test_checked_again_when_it_goes(self, remind, owner, verified, mailoutbox, alice):
        from projects.tasks import send_due_reminder_email

        project = make(owner, "Apollo", day(1))
        owner.patch(f"{PROJECTS}{project['id']}/", {"status": "done"}, format="json")
        assert send_due_reminder_email(alice.pk, [project["id"]]) == 0
        assert send_due_reminder_email(alice.pk + 999, [project["id"]]) == 0
        assert mailoutbox == []

    def test_one_bad_project_spares_the_rest_and_is_tried_again(
        self, remind, owner, verified, mailoutbox, monkeypatch
    ):
        import notifications.services as services

        make(owner, "Apollo", day(1))
        make(owner, "Gemini", day(1))
        real = services.notify

        def flaky(users, kind, *, project, **kwargs):
            if project.name == "Apollo":
                raise RuntimeError("database hiccup")
            return real(users, kind, project=project, **kwargs)

        monkeypatch.setattr(services, "notify", flaky)
        assert remind() == 1
        assert "Gemini" in mailoutbox[0].body and "Apollo" not in mailoutbox[0].body
        assert Project.all_tenants.get(name="Apollo").reminded_for is None
        monkeypatch.setattr(services, "notify", real)
        assert remind() == 1  # Apollo, this time.

    def test_a_failed_send_is_retried(self, owner, verified, alice, monkeypatch):
        from celery.exceptions import Retry

        import accounts.emails as emails
        from projects.tasks import send_due_reminder_email

        project = make(owner, "Apollo", day(1))
        tries = []

        def down(*args, **kwargs):
            tries.append(1)
            raise OSError("mail server said no")

        monkeypatch.setattr(emails, "send_template_mail", down)
        # Celery schedules it again (tests propagate that as Retry).
        with pytest.raises(Retry, match="Retry in 600s"):
            send_due_reminder_email.apply(args=[alice.pk, [project["id"]]])
        assert len(tries) == 1

    def test_a_name_with_a_line_break_still_makes_a_subject(
        self, remind, owner, verified, mailoutbox
    ):
        make(owner, "Launch\nplan", day(1))
        remind()
        assert mailoutbox[0].subject == "Launch plan is due tomorrow"

    def test_the_setting_is_in_the_account_export(self, owner, verified, client_for):
        owner.patch("/api/auth/preferences/", {"due_reminders": False}, format="json")
        export = owner.get("/api/auth/account/export/").json()
        assert export["email_verification"]["mail_on_due_reminders"] is False
