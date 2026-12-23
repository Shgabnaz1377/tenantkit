"""Listing and ending one's own sessions."""

import pytest
from rest_framework.test import APIClient

from accounts.models import SessionDetail

from .conftest import PASSWORD

SESSIONS = "/api/auth/sessions/"
END_OTHERS = "/api/auth/sessions/end-others/"
REFRESH = "/api/auth/refresh/"


def sign_in(username, agent="", **extra):
    client = APIClient()
    response = client.post(
        "/api/auth/login/",
        {"username": username, "password": PASSWORD},
        format="json",
        HTTP_USER_AGENT=agent,
        **extra,
    )
    assert response.status_code == 200, response.content
    body = response.json()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {body['access']}")
    client.refresh_token = body["refresh"]
    return client


def refresh_works(client) -> bool:
    response = APIClient().post(REFRESH, {"refresh": client.refresh_token}, format="json")
    return response.status_code == 200


@pytest.mark.django_db
class TestSessions:
    def test_lists_each_device_and_marks_this_one(self, alice):
        laptop = sign_in("alice", "Mozilla/5.0 (Macintosh) Firefox/140.0")
        sign_in("alice", "Mozilla/5.0 (iPhone) Safari/18")
        rows = laptop.get(SESSIONS).json()
        assert len(rows) == 2
        agents = {r["user_agent"]: r for r in rows}
        assert agents["Mozilla/5.0 (Macintosh) Firefox/140.0"]["current"] is True
        assert agents["Mozilla/5.0 (iPhone) Safari/18"]["current"] is False
        assert all(r["ip_address"] == "127.0.0.1" for r in rows)

    def test_only_your_own(self, alice, bob):
        sign_in("bob")
        assert len(sign_in("alice").get(SESSIONS).json()) == 1

    def test_ending_one_stops_its_refresh_token(self, alice):
        phone = sign_in("alice", "phone")
        laptop = sign_in("alice", "laptop")
        phone_row = next(r for r in laptop.get(SESSIONS).json() if r["user_agent"] == "phone")
        url = f"{SESSIONS}{phone_row['id']}/"
        assert laptop.delete(url, {"password": "wrong"}, format="json").status_code == 400
        assert refresh_works(phone)
        assert laptop.delete(url, {"password": PASSWORD}, format="json").status_code == 204
        assert not refresh_works(phone)
        assert refresh_works(laptop)
        assert [r["user_agent"] for r in laptop.get(SESSIONS).json()] == ["laptop"]

    def test_cannot_end_someone_elses(self, alice, bob):
        bobs = sign_in("bob")
        bob_id = bobs.get(SESSIONS).json()[0]["id"]
        response = sign_in("alice").delete(
            f"{SESSIONS}{bob_id}/", {"password": PASSWORD}, format="json"
        )
        assert response.status_code == 404
        assert refresh_works(bobs)

    def test_end_others_keeps_this_one(self, alice):
        others = [sign_in("alice", f"device {i}") for i in range(3)]
        here = sign_in("alice", "here")
        assert here.post(END_OTHERS, {"password": "wrong"}, format="json").status_code == 400
        assert all(refresh_works(c) for c in others)
        assert here.post(END_OTHERS, {"password": PASSWORD}, format="json").json() == {"ended": 3}
        assert not any(refresh_works(c) for c in others)
        assert refresh_works(here)

    def test_end_others_refuses_a_token_without_a_session(self, alice):
        from rest_framework_simplejwt.tokens import RefreshToken

        other = sign_in("alice")
        # Not through access_token_for: no sid, as tokens issued before sessions were tracked.
        access = RefreshToken.for_user(alice).access_token
        assert "sid" not in access
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
        response = client.post(END_OTHERS, {"password": PASSWORD}, format="json")
        assert response.status_code == 409
        assert refresh_works(other)

    def test_deleting_the_account_removes_its_session_details(self, alice):
        client = sign_in("alice", "laptop")
        assert SessionDetail.objects.exists()
        response = client.post("/api/auth/account/delete/", {"password": PASSWORD}, format="json")
        assert response.status_code == 200
        assert not SessionDetail.objects.exists()

    def test_sign_out_everywhere_empties_the_list(self, alice):
        old = sign_in("alice")
        old.post(
            "/api/auth/logout/", {"refresh": old.refresh_token, "everywhere": True}, format="json"
        )
        assert len(sign_in("alice").get(SESSIONS).json()) == 1

    def test_refresh_updates_last_used(self, alice):
        from datetime import timedelta

        from django.utils import timezone

        client = sign_in("alice")
        long_ago = timezone.now() - timedelta(hours=1)
        SessionDetail.objects.update(last_used_at=long_ago)
        assert refresh_works(client)
        assert SessionDetail.objects.get().last_used_at > long_ago

    def test_a_garbled_forwarded_address_is_unknown(self, alice, settings):
        settings.REST_FRAMEWORK = {**settings.REST_FRAMEWORK, "NUM_PROXIES": 1}
        from rest_framework.settings import api_settings

        api_settings.reload()
        try:
            client = sign_in("alice", HTTP_X_FORWARDED_FOR="not-an-ip")
            assert client.get(SESSIONS).json()[0]["ip_address"] is None
        finally:
            settings.REST_FRAMEWORK = {**settings.REST_FRAMEWORK, "NUM_PROXIES": 0}
            api_settings.reload()

    def test_needs_a_session(self, api):
        assert api.get(SESSIONS).status_code == 401
