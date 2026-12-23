import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from tenancy.models import Membership, Tenant

PASSWORD = "correct-horse-battery"


@pytest.fixture
def acme(db):
    return Tenant.objects.create(slug="acme", name="Acme")


@pytest.fixture
def globex(db):
    return Tenant.objects.create(slug="globex", name="Globex")


def _user(username, **memberships):
    user = get_user_model().objects.create_user(
        username=username, email=f"{username}@example.com", password=PASSWORD
    )
    for tenant, role in memberships.values():
        Membership.objects.create(user=user, tenant=tenant, role=role)
    return user


@pytest.fixture
def alice(acme, globex):
    """Owner of acme, plain member of globex."""
    return _user(
        "alice",
        a=(acme, Membership.Role.OWNER),
        b=(globex, Membership.Role.MEMBER),
    )


@pytest.fixture
def bob(globex):
    """Owner of globex only."""
    return _user("bob", a=(globex, Membership.Role.OWNER))


@pytest.fixture
def api():
    return APIClient()


@pytest.fixture
def login(api):
    """Log in through the real endpoint; return the response JSON."""

    def _login(username, tenant=None, password=PASSWORD):
        body = {"username": username, "password": password}
        if tenant:
            body["tenant"] = tenant
        response = api.post("/api/auth/login/", body, format="json")
        assert response.status_code == 200, response.content
        return response.json()

    return _login


@pytest.fixture
def client_for(login):
    """An APIClient authenticated as ``username`` inside ``tenant``."""

    def _client_for(username, tenant):
        tokens = login(username, tenant)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}", HTTP_X_TENANT=tenant)
        client._refresh = tokens["refresh"]
        return client

    return _client_for


@pytest.fixture(autouse=True)
def _clear_cache():
    """Throttle counters live in the cache; no test may inherit another's."""
    from django.core.cache import cache

    cache.clear()
    yield
    cache.clear()
