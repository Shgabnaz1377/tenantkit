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

import contextlib
import http.client
import ipaddress
import socket
import ssl
import threading
import time
from dataclasses import dataclass
from urllib.parse import quote, urlsplit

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


# IPv6 ranges that carry an IPv4 address a gateway may forward to.
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_LOCAL_NAT64 = ipaddress.ip_network("64:ff9b:1::/48")
_IPV4_COMPATIBLE = ipaddress.ip_network("::/96")  # Deprecated, but still routed by some stacks.


def _allowed_ip(ip: str) -> bool:
    address = ipaddress.ip_address(ip.split("%", 1)[0])
    if isinstance(address, ipaddress.IPv6Address):
        if address in _LOCAL_NAT64 or address in _IPV4_COMPATIBLE or address.teredo:
            return False
        embedded = address.ipv4_mapped or address.sixtofour
        if address in _NAT64:
            embedded = ipaddress.IPv4Address(int(address) & 0xFFFFFFFF)
        if embedded is not None:
            address = embedded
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
        host = host.encode("idna").decode("ascii")
    except UnicodeError:
        raise BlockedURL("The host name isn't valid.") from None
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
    # Percent-encode anything outside ASCII; leave existing escapes alone.
    path = quote(parts.path or "/", safe="/%:@!$&'()*+,;=-._~")
    if parts.query:
        path = f"{path}?{quote(parts.query, safe='/%:@!$&()*+,;=-._~?')}"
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
        self.sock = self.live_sock = socket.create_connection((self._ip, self.port), self.timeout)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """Connects to the checked address but verifies the certificate for the host."""

    def __init__(self, host, port, ip, timeout):
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())
        self._ip = ip

    def connect(self):
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        self.sock = self.live_sock = self._context.wrap_socket(sock, server_hostname=self.host)


def _clean(text: str, limit: int) -> str:
    return text.replace("\x00", "")[:limit]  # PostgreSQL text can't hold NUL.


def post(url: str, body: bytes, headers: dict[str, str]) -> Result:
    """POST ``body``; never raises: any trouble ends up in ``error``.

    ``WEBHOOK_TIMEOUT`` bounds each network step, and three times that bounds
    the whole exchange, so a receiver that drips its answer a byte at a time
    can't hold a worker (or outlast the delivery's lease).
    """
    started = time.monotonic()

    def done(status=None, text="", error=""):
        elapsed = int((time.monotonic() - started) * 1000)
        return Result(
            status=status, body=_clean(text, 500), error=_clean(error, 200), duration_ms=elapsed
        )

    try:
        scheme, host, port, path = check_url(url)
        ip = resolve(host, port)
    except BlockedURL as exc:
        return done(error=str(exc))
    cls = _PinnedHTTPSConnection if scheme == "https" else _PinnedHTTPConnection
    connection = cls(host, port, ip, timeout=settings.WEBHOOK_TIMEOUT)
    cut = threading.Event()
    watchdog = threading.Timer(total_timeout(), _cut, args=(connection, cut))
    watchdog.daemon = True
    watchdog.start()
    too_slow = f"Took longer than {total_timeout():g} seconds."
    try:
        connection.request("POST", path, body=body, headers=headers)
        response = connection.getresponse()
        text = response.read(2048).decode("utf-8", errors="replace")
        # A cut can end the read early without an error; it's still a timeout.
        return done(error=too_slow) if cut.is_set() else done(status=response.status, text=text)
    except Exception as exc:  # Anything at all: the caller records it as a failed attempt.
        if cut.is_set():
            return done(error=too_slow)
        return done(error=f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__)
    finally:
        watchdog.cancel()
        connection.close()


def total_timeout() -> float:
    return settings.WEBHOOK_TIMEOUT * 3


def _cut(connection, cut: threading.Event) -> None:
    """Wake a blocked read by shutting the socket (close alone may not).

    ``connection.sock`` is unset once the response owns the socket, hence ``live_sock``.
    """
    cut.set()
    sock = getattr(connection, "live_sock", None)
    if sock is not None:
        with contextlib.suppress(OSError):
            sock.shutdown(socket.SHUT_RDWR)
