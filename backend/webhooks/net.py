"""Sending webhook requests without letting tenants reach internal hosts.

An endpoint URL is chosen by a tenant admin, so a careless server would POST
wherever it points: cloud metadata services, the database, an admin panel on
localhost. Here every address the host resolves to must be public, the
connection goes to the address that was checked (so a second DNS answer
can't swap in a private one), and redirects are never followed.

``WEBHOOK_ALLOW_PRIVATE`` turns the address check off and ``WEBHOOK_ALLOW_HTTP``
allows plain http, for local development and tests only.
"""

from __future__ import annotations

import http.client
import ipaddress
import socket
import ssl
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

from django.conf import settings


class BlockedURL(ValueError):
    """The URL may not be used for a webhook. The message says why, for people."""


@dataclass
class Result:
    status: int | None
    body: str
    error: str
    duration_ms: int

    @property
    def ok(self) -> bool:
        return self.status is not None and 200 <= self.status < 300


def _allowed_ip(ip: str) -> bool:
    address = ipaddress.ip_address(ip)
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return address.is_global and not address.is_multicast


def check_url(url: str) -> tuple[str, str, int, str]:
    """Check the URL's form (not DNS). Return (scheme, host, port, path)."""
    parts = urlsplit(url)
    allowed = {"https", "http"} if settings.WEBHOOK_ALLOW_HTTP else {"https"}
    if parts.scheme not in allowed:
        raise BlockedURL("Use an https:// URL.")
    if parts.username or parts.password:
        raise BlockedURL("Leave the user name and password out of the URL.")
    host = parts.hostname
    if not host:
        raise BlockedURL("Enter a URL with a host name.")
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        raise BlockedURL("The port isn't valid.") from None
    if not settings.WEBHOOK_ALLOW_PRIVATE:
        if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
            raise BlockedURL("Webhooks can't go to private addresses.")
        try:
            literal = ipaddress.ip_address(host)
        except ValueError:
            literal = None
        if literal is not None and not _allowed_ip(str(literal)):
            raise BlockedURL("Webhooks can't go to private addresses.")
    path = parts.path or "/"
    if parts.query:
        path = f"{path}?{parts.query}"
    return parts.scheme, host, port, path


def resolve(host: str, port: int) -> str:
    """The address to connect to: the first one, after checking all of them."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise BlockedURL("The host name doesn't resolve.") from None
    addresses = [info[4][0] for info in infos]
    if not addresses:
        raise BlockedURL("The host name doesn't resolve.")
    if not settings.WEBHOOK_ALLOW_PRIVATE and not all(_allowed_ip(a) for a in addresses):
        raise BlockedURL("Webhooks can't go to private addresses.")
    return addresses[0]


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host, port, ip, timeout):
        super().__init__(host, port, timeout=timeout)
        self._ip = ip

    def connect(self):
        self.sock = socket.create_connection((self._ip, self.port), self.timeout)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """Connects to the checked address but verifies the certificate for the host."""

    def __init__(self, host, port, ip, timeout):
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())
        self._ip = ip

    def connect(self):
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def post(url: str, body: bytes, headers: dict[str, str]) -> Result:
    """POST ``body``; never raises for network trouble, which ends up in ``error``."""
    started = time.monotonic()

    def done(status=None, text="", error=""):
        elapsed = int((time.monotonic() - started) * 1000)
        return Result(status=status, body=text[:500], error=error[:200], duration_ms=elapsed)

    try:
        scheme, host, port, path = check_url(url)
        ip = resolve(host, port)
    except BlockedURL as exc:
        return done(error=str(exc))
    cls = _PinnedHTTPSConnection if scheme == "https" else _PinnedHTTPConnection
    connection = cls(host, port, ip, timeout=settings.WEBHOOK_TIMEOUT)
    try:
        connection.request("POST", path, body=body, headers=headers)
        response = connection.getresponse()
        text = response.read(2048).decode("utf-8", errors="replace")
        return done(status=response.status, text=text)
    except (OSError, http.client.HTTPException) as exc:
        return done(error=f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__)
    finally:
        connection.close()
