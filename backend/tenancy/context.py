"""The "current tenant" for the running request or task.

A ContextVar (not a thread-local) so the value is isolated per thread *and* per
asyncio task. Tenant-scoped managers read it; nothing else should.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .models import Tenant

_current_tenant: ContextVar[Tenant | None] = ContextVar("tenantkit_current_tenant", default=None)


class TenantNotSetError(RuntimeError):
    """A tenant-scoped query or write ran without an active tenant."""


class CrossTenantWriteError(RuntimeError):
    """An object belonging to one tenant was saved while another tenant is active."""


def get_current_tenant() -> Tenant | None:
    return _current_tenant.get()


def require_current_tenant() -> Tenant:
    tenant = _current_tenant.get()
    if tenant is None:
        raise TenantNotSetError(
            "No active tenant. Wrap the code in tenant_context(tenant) or use the "
            "explicit `all_tenants` manager if you really mean every tenant."
        )
    return tenant


def activate(tenant: Tenant) -> Token:
    return _current_tenant.set(tenant)


def deactivate(token: Token) -> None:
    _current_tenant.reset(token)


@contextmanager
def tenant_context(tenant: Tenant) -> Iterator[Tenant]:
    token = activate(tenant)
    try:
        yield tenant
    finally:
        deactivate(token)


@contextmanager
def no_tenant() -> Iterator[None]:
    """Run with no tenant active, for deliberate cross-tenant work (e.g. deleting
    a user, whose rows in every tenant must be updated). Row-level security
    steps aside too, so keep what runs inside small and explicit."""
    token = _current_tenant.set(None)
    try:
        yield None
    finally:
        _current_tenant.reset(token)
