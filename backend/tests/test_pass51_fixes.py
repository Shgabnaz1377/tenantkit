"""Fixes from the 51st bug-hunt pass (backend)."""

import pytest

pytestmark = pytest.mark.django_db
SIGNUP = "/api/auth/signup/"


def test_a_username_that_grows_too_long_when_folded_is_refused(api):
    response = api.post(
        SIGNUP,
        {"username": "\ufb03" * 150, "email": "x@example.com", "password": "a long pass 42!"},
        format="json",
    )
    assert response.status_code == 400, response.content
    assert "username" in response.json()


def test_an_address_longer_than_the_column_is_refused(api):
    address = "a" * 60 + "@" + ".".join(["b" * 60] * 4) + ".com"
    assert len(address) > 254
    response = api.post(
        SIGNUP,
        {"username": "longmail", "email": address, "password": "a long pass 42!"},
        format="json",
    )
    assert response.status_code == 400, response.content
    assert "email" in response.json()
