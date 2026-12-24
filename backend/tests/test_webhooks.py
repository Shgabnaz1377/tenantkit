"""Outgoing webhooks: endpoints, deliveries, retries, signatures and address checks."""

import json
import socket
import threading
import time
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from django.core import checks
from django.utils import timezone

from audit.log import Action, record
from audit.models import AuditEvent
from tenancy.models import Membership
from webhooks import dispatch, net, signing, tasks
from webhooks.models import Delivery, Endpoint

HOOKS = "/api/webhooks/"
URL = "https://hooks.example.com/in"


class Sent:
    """Stands in for net.post: records requests and answers with ``status``."""

    def __init__(self):
        self.requests = []
        self.status = 200
        self.error = ""

    def __call__(self, url, body, headers):
        self.requests.append({"url": url, "body": body, "headers": headers})
        if self.error:
            return net.Result(status=None, body="", error=self.error, duration_ms=3)
        return net.Result(status=self.status, body="ok", error="", duration_ms=3)

    @property
    def last(self):
        return json.loads(self.requests[-1]["body"])


@pytest.fixture
def sent(monkeypatch):
    fake = Sent()
    monkeypatch.setattr(net, "post", fake)
    return fake


@pytest.fixture
def owner(alice, client_for):
    return client_for("alice", "acme")


@pytest.fixture
def on_commit(django_capture_on_commit_callbacks):
    return lambda: django_capture_on_commit_callbacks(execute=True)


def add(session, **body):
    response = session.post(HOOKS, {"url": URL, **body}, format="json")
    assert response.status_code == 201, response.content
    return response.json()


@pytest.mark.django_db
class TestEndpoints:
    def test_create_shows_the_secret_once(self, owner, acme):
        body = add(owner, events=["project.created", "project.created"])
        assert body["secret"].startswith("whsec_")
        assert body["events"] == ["project.created"]
        listed = owner.get(HOOKS).json()
        assert [e["url"] for e in listed] == [URL]
        assert "secret" not in listed[0]
        event = AuditEvent.all_tenants.get(tenant=acme, action="webhook.created")
        assert event.data == {"url": URL, "events": ["project.created"]}

    def test_members_cannot_see_or_add(self, alice, bob, acme, client_for):
        Membership.objects.create(user=bob, tenant=acme, role="member")
        member = client_for("bob", "acme")
        assert member.get(HOOKS).status_code == 403
        assert member.post(HOOKS, {"url": URL}, format="json").status_code == 403

    def test_tenants_see_only_their_own(self, owner, bob, client_for):
        add(owner)
        assert client_for("bob", "globex").get(HOOKS).json() == []

    @pytest.mark.parametrize(
        ("url", "message"),
        [
            ("http://hooks.example.com/", "Use an https:// URL."),
            ("ftp://hooks.example.com/", "Use an https:// URL."),
            ("https://user:pw@hooks.example.com/", "Leave the user name"),
            ("https://localhost/", "private addresses"),
            ("https://app.internal/", "private addresses"),
            ("https://127.0.0.1/", "private addresses"),
            ("https://10.1.2.3/", "private addresses"),
            ("https://169.254.169.254/latest/meta-data", "private addresses"),
            ("https://[::1]/", "private addresses"),
            ("https://[::ffff:192.168.0.1]/", "private addresses"),
            ("https://hooks.example.com:99999/", "port"),
        ],
    )
    def test_refuses_unsafe_urls(self, owner, url, message):
        response = owner.post(HOOKS, {"url": url}, format="json")
        assert response.status_code == 400
        assert message in response.json()["url"][0]

    def test_unknown_events_are_refused(self, owner):
        response = owner.post(HOOKS, {"url": URL, "events": ["nope"]}, format="json")
        assert response.status_code == 400

    def test_limit_comes_from_the_plan(self, owner, acme):
        acme.plan = "free"  # One webhook.
        acme.save()
        add(owner)
        response = owner.post(HOOKS, {"url": URL}, format="json")
        assert response.status_code == 403
        assert response.json()["code"] == "plan_limit"

    def test_update_is_audited_and_turning_on_resets_failures(self, owner, acme):
        hook = add(owner)
        Endpoint.all_tenants.filter(pk=hook["id"]).update(
            is_active=False, failure_streak=30, disabled_at=timezone.now()
        )
        response = owner.patch(f"{HOOKS}{hook['id']}/", {"is_active": True}, format="json")
        assert response.status_code == 200
        assert response.json()["failure_streak"] == 0
        assert response.json()["disabled_at"] is None
        event = AuditEvent.all_tenants.get(tenant=acme, action="webhook.updated")
        assert event.data == {"is_active": True}
        owner.patch(f"{HOOKS}{hook['id']}/", {"description": "x"}, format="json")
        assert AuditEvent.all_tenants.filter(action="webhook.updated").count() == 1

    def test_put_is_not_offered(self, owner):
        hook = add(owner)
        assert owner.put(f"{HOOKS}{hook['id']}/", {"url": URL}, format="json").status_code == 405

    def test_delete_and_rotate(self, owner, acme):
        hook = add(owner)
        rotated = owner.post(f"{HOOKS}{hook['id']}/rotate-secret/").json()["secret"]
        assert rotated != hook["secret"]
        assert Endpoint.all_tenants.get(pk=hook["id"]).secret == rotated
        assert owner.delete(f"{HOOKS}{hook['id']}/").status_code == 204
        actions = set(AuditEvent.all_tenants.filter(tenant=acme).values_list("action", flat=True))
        assert {"webhook.secret_rotated", "webhook.deleted"} <= actions

    def test_event_types(self, owner):
        values = [e["value"] for e in owner.get(f"{HOOKS}events/").json()]
        assert "project.created" in values and "webhook.created" in values

    def test_api_keys_are_refused(self, owner):
        key = owner.post("/api/api-keys/", {"name": "k", "read_only": False}, format="json")
        from rest_framework.test import APIClient

        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Api-Key {key.json()['key']}")
        assert client.get(HOOKS).status_code == 403

    def test_in_the_tenant_export_without_the_secret(self, owner):
        hook = add(owner)
        response = owner.get("/api/tenant/export/")
        exported = json.loads(
            b"".join(response.streaming_content) if response.streaming else response.content
        )
        assert exported["webhooks"][0]["url"] == URL
        assert hook["secret"] not in json.dumps(exported)


@pytest.mark.django_db
class TestDelivery:
    def test_audited_events_are_sent_signed(self, owner, acme, sent, on_commit):
        hook = add(owner, events=["project.created"])
        with on_commit():
            owner.post("/api/projects/", {"name": "Apollo"}, format="json")
        request = sent.requests[-1]
        body = sent.last
        assert body["type"] == "project.created"
        assert body["tenant"] == "acme"
        assert body["actor"] == "alice"
        assert body["target"]["name"] == "Apollo"
        assert request["headers"]["Tenantkit-Event"] == "project.created"
        assert request["headers"]["Tenantkit-Delivery"] == body["id"]
        assert signing.verify(
            hook["secret"], request["body"], request["headers"]["Tenantkit-Signature"]
        )
        delivery = Delivery.all_tenants.get()
        assert delivery.status == "succeeded"
        assert delivery.attempts == 1
        assert delivery.response_status == 200

    def test_only_wanted_events_and_active_endpoints(self, owner, acme, sent, on_commit):
        add(owner, events=["member.invited"])
        off = add(owner)
        owner.patch(f"{HOOKS}{off['id']}/", {"is_active": False}, format="json")
        with on_commit():
            owner.post("/api/projects/", {"name": "Apollo"}, format="json")
        assert sent.requests == []

    def test_other_tenants_events_are_not_sent(self, owner, bob, globex, sent, on_commit):
        add(owner)
        with on_commit():
            record(globex, Action.PROJECT_CREATED, data={})
        assert sent.requests == []

    def test_failures_back_off_then_give_up(self, owner, sent, on_commit, settings):
        settings.WEBHOOK_DISABLE_AFTER_FAILURES = 100
        hook = add(owner, events=["project.created"])
        sent.status = 500
        with on_commit():
            owner.post("/api/projects/", {"name": "Apollo"}, format="json")
        delivery = Delivery.all_tenants.get()
        assert delivery.status == "pending"
        assert delivery.error == "HTTP 500"
        assert delivery.next_attempt_at > timezone.now() + timedelta(seconds=50)
        # Not due yet: the sweep leaves it alone.
        assert tasks.retry_webhook_deliveries() == 0
        for _ in range(dispatch.MAX_ATTEMPTS - 1):
            Delivery.all_tenants.update(next_attempt_at=timezone.now())
            assert tasks.retry_webhook_deliveries() == 1
        delivery.refresh_from_db()
        assert delivery.status == "failed"
        assert delivery.attempts == dispatch.MAX_ATTEMPTS
        assert delivery.next_attempt_at is None
        assert len({json.loads(r["body"])["id"] for r in sent.requests}) == 1
        assert Endpoint.all_tenants.get(pk=hook["id"]).failure_streak == dispatch.MAX_ATTEMPTS

    def test_a_success_resets_the_failure_streak(self, owner, sent, on_commit):
        hook = add(owner)
        Endpoint.all_tenants.filter(pk=hook["id"]).update(failure_streak=7)
        with on_commit():
            owner.post(f"{HOOKS}{hook['id']}/ping/")
        assert Endpoint.all_tenants.get(pk=hook["id"]).failure_streak == 0

    def test_turns_off_after_too_many_failures(self, owner, acme, sent, on_commit, settings):
        settings.WEBHOOK_DISABLE_AFTER_FAILURES = 2
        hook = add(owner, events=["project.created"])
        sent.error = "ConnectionRefusedError: refused"
        with on_commit():
            owner.post("/api/projects/", {"name": "A"}, format="json")
            owner.post("/api/projects/", {"name": "B"}, format="json")
        endpoint = Endpoint.all_tenants.get(pk=hook["id"])
        assert not endpoint.is_active
        assert endpoint.disabled_at is not None
        assert set(Delivery.all_tenants.values_list("status", flat=True)) == {"failed"}
        event = AuditEvent.all_tenants.get(tenant=acme, action="webhook.disabled")
        assert event.actor is None and event.data["failures"] == 2
        # Nothing more is sent to it.
        Delivery.all_tenants.update(status="pending", next_attempt_at=timezone.now())
        assert tasks.retry_webhook_deliveries() == 0

    def test_a_held_delivery_is_not_sent_twice(self, owner, sent):
        hook = add(owner)
        endpoint = Endpoint.all_tenants.get(pk=hook["id"])
        delivery = dispatch.create(endpoint, "ping", {"type": "ping"})
        assert dispatch.attempt(delivery.pk) is not None
        assert dispatch.attempt(delivery.pk) is None  # Finished.
        Delivery.all_tenants.filter(pk=delivery.pk).update(
            status="pending", next_attempt_at=timezone.now() + dispatch.LEASE
        )
        assert dispatch.attempt(delivery.pk) is None  # Leased by another attempt.
        assert len(sent.requests) == 1

    def test_endpoint_deleted_during_an_attempt(self, owner, monkeypatch):
        hook = add(owner)
        endpoint = Endpoint.all_tenants.get(pk=hook["id"])
        delivery = dispatch.create(endpoint, "ping", {"type": "ping"})

        def post(url, body, headers):
            Endpoint.all_tenants.filter(pk=hook["id"]).delete()
            return net.Result(status=200, body="", error="", duration_ms=1)

        monkeypatch.setattr(net, "post", post)
        dispatch.attempt(delivery.pk)
        assert not Delivery.all_tenants.exists()

    def test_ping_deliveries_and_redeliver(self, owner, sent, on_commit):
        hook = add(owner, events=["project.created"])  # A ping is sent whatever the filter.
        with on_commit():
            ping = owner.post(f"{HOOKS}{hook['id']}/ping/")
        assert ping.status_code == 202
        assert sent.last["type"] == "ping"
        listed = owner.get(f"{HOOKS}{hook['id']}/deliveries/").json()
        assert len(listed["results"]) == 1 and listed["results"][0]["status"] == "succeeded"
        assert "count" not in listed and listed["next"] is None
        failed = owner.get(f"{HOOKS}{hook['id']}/deliveries/?status=failed").json()
        assert failed["results"] == []
        delivery_id = listed["results"][0]["id"]
        with on_commit():
            again = owner.post(f"{HOOKS}{hook['id']}/deliveries/{delivery_id}/redeliver/")
        assert again.status_code == 202
        assert len(sent.requests) == 2
        assert sent.requests[0]["headers"]["Tenantkit-Delivery"] == sent.last["id"]
        assert Delivery.all_tenants.get().attempts == 1

    def test_redeliver_refuses_pending_and_inactive(self, owner, sent):
        hook = add(owner)
        endpoint = Endpoint.all_tenants.get(pk=hook["id"])
        delivery = dispatch.create(endpoint, "ping", {"type": "ping"})
        path = f"{HOOKS}{hook['id']}/deliveries/{delivery.pk}/redeliver/"
        assert owner.post(path).json()["code"] == "delivery_pending"
        owner.patch(f"{HOOKS}{hook['id']}/", {"is_active": False}, format="json")
        assert owner.post(path).json()["code"] == "webhook_inactive"
        assert owner.post(f"{HOOKS}{hook['id']}/ping/").status_code == 409

    def test_redeliver_only_this_endpoints_deliveries(self, owner, sent):
        one, two = add(owner), add(owner)
        delivery = dispatch.create(Endpoint.all_tenants.get(pk=one["id"]), "ping", {})
        path = f"{HOOKS}{two['id']}/deliveries/{delivery.pk}/redeliver/"
        assert owner.post(path).status_code == 404

    def test_prune_keeps_recent_and_pending(self, owner, sent):
        hook = add(owner, events=["project.created"])
        endpoint = Endpoint.all_tenants.get(pk=hook["id"])
        old = timezone.now() - timedelta(days=40)
        for status in ("succeeded", "failed", "pending"):
            d = dispatch.create(endpoint, "ping", {})
            Delivery.all_tenants.filter(pk=d.pk).update(created_at=old, status=status)
        dispatch.create(endpoint, "ping", {})
        assert tasks.prune_webhook_deliveries() == 2
        assert Delivery.all_tenants.count() == 2


class TestSigning:
    def test_round_trip_and_tampering(self):
        secret = signing.new_secret()
        header = signing.sign(secret, b'{"a":1}')
        assert signing.verify(secret, b'{"a":1}', header)
        assert not signing.verify(secret, b'{"a":2}', header)
        assert not signing.verify("whsec_other", b'{"a":1}', header)
        assert not signing.verify(secret, b"{}", "garbage")

    def test_old_timestamps_are_refused(self):
        secret = signing.new_secret()
        header = signing.sign(secret, b"{}", timestamp=1)
        assert not signing.verify(secret, b"{}", header)


class _Receiver(BaseHTTPRequestHandler):
    received: list = []

    def do_POST(self):
        length = int(self.headers["Content-Length"])
        type(self).received.append((self.path, dict(self.headers), self.rfile.read(length)))
        if self.path.startswith("/drip"):
            self.send_response(200)
            self.end_headers()
            for _ in range(20):
                self.wfile.write(b"x")
                self.wfile.flush()
                time.sleep(0.3)
            return
        if self.path.startswith("/nul"):
            self.send_response(500)
            self.end_headers()
            self.wfile.write(b"bad\x00body")
            return
        status = 302 if self.path.startswith("/redirect") else 204
        self.send_response(status)
        if status == 302:
            self.send_header("Location", "http://169.254.169.254/")
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def receiver(settings):
    settings.WEBHOOK_ALLOW_HTTP = True
    settings.WEBHOOK_ALLOW_PRIVATE = True
    _Receiver.received = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Receiver)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


class TestNet:
    def test_posts_to_a_real_server(self, receiver):
        result = net.post(f"http://{receiver}/in?x=1", b"{}", {"X-Test": "1"})
        assert result.ok and result.status == 204
        path, headers, body = _Receiver.received[0]
        assert path == "/in?x=1" and headers["X-Test"] == "1" and body == b"{}"

    def test_redirects_are_not_followed(self, receiver):
        result = net.post(f"http://{receiver}/redirect", b"{}", {})
        assert result.status == 302 and not result.ok
        assert len(_Receiver.received) == 1

    def test_https_checks_the_certificate(self, receiver):
        result = net.post(f"https://{receiver}/", b"{}", {})
        assert result.status is None and "SSL" in result.error

    def test_connection_errors_are_reported(self, settings):
        settings.WEBHOOK_ALLOW_HTTP = True
        settings.WEBHOOK_ALLOW_PRIVATE = True
        settings.WEBHOOK_TIMEOUT = 1
        result = net.post("http://127.0.0.1:9/", b"{}", {})
        assert result.status is None and result.error

    def test_names_resolving_to_private_addresses_are_refused(self, monkeypatch):
        monkeypatch.setattr(
            net.socket,
            "getaddrinfo",
            lambda *a, **k: [
                (2, 1, 6, "", ("93.184.216.34", 443)),
                (2, 1, 6, "", ("10.0.0.5", 443)),
            ],
        )
        result = net.post("https://sneaky.example.com/", b"{}", {})
        assert result.status is None and "private" in result.error

    def test_unresolvable_names(self, monkeypatch):
        def fail(*args, **kwargs):
            raise net.socket.gaierror("nope")

        monkeypatch.setattr(net.socket, "getaddrinfo", fail)
        assert "doesn't resolve" in net.post("https://nowhere.example.com/", b"{}", {}).error

    def test_connects_to_the_checked_address(self, monkeypatch, settings):
        settings.WEBHOOK_ALLOW_HTTP = True
        monkeypatch.setattr(
            net.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("93.184.216.34", 80))]
        )
        seen = []

        def connect(address, timeout):
            seen.append(address)
            raise OSError("stop here")

        monkeypatch.setattr(net.socket, "create_connection", connect)
        result = net.post("http://public.example.com/", b"{}", {})
        assert seen == [("93.184.216.34", 80)]
        assert "stop here" in result.error


def test_deploy_check_warns_about_dev_settings(settings):
    settings.WEBHOOK_ALLOW_PRIVATE = True
    ids = [m.id for m in checks.run_checks(include_deployment_checks=True, tags=["security"])]
    assert "webhooks.W001" in ids and "webhooks.W002" not in ids


class TestNetEdges:
    def test_non_ascii_urls_are_encoded(self, receiver):
        assert net.check_url("https://bücher.example/ü?q=é")[1:] == (
            "xn--bcher-kva.example",
            443,
            "/%C3%BC?q=%C3%A9",
        )
        assert net.post(f"http://{receiver}/hoo%6b/ü", b"{}", {}).ok
        assert _Receiver.received[0][0] == "/hoo%6b/%C3%BC"

    def test_nul_bytes_in_answers_are_dropped(self, receiver):
        result = net.post(f"http://{receiver}/nul", b"{}", {})
        assert result.status == 500 and result.body == "badbody"

    def test_a_dripping_answer_is_cut_off(self, receiver, settings):
        settings.WEBHOOK_TIMEOUT = 1
        started = time.monotonic()
        result = net.post(f"http://{receiver}/drip", b"{}", {})
        assert time.monotonic() - started < 5
        assert result.status is None and "longer than 3" in result.error

    def test_a_dripping_tls_handshake_is_bounded(self, settings):
        # A "server" that answers the TLS hello one byte at a time, forever.
        settings.WEBHOOK_ALLOW_PRIVATE = True
        settings.WEBHOOK_TIMEOUT = 1
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        stop = threading.Event()

        def drip():
            conn, _ = listener.accept()
            with conn:
                while not stop.is_set():
                    try:
                        conn.sendall(b"\x16")
                    except OSError:
                        return
                    time.sleep(0.3)

        threading.Thread(target=drip, daemon=True).start()
        started = time.monotonic()
        try:
            result = net.post(f"https://127.0.0.1:{listener.getsockname()[1]}/", b"{}", {})
        finally:
            stop.set()
            listener.close()
        # CPython bounds the whole handshake by the socket timeout (a deadline, not
        # per read), so it ends after WEBHOOK_TIMEOUT, well inside the overall cap.
        assert time.monotonic() - started < 3
        assert result.status is None and "timed out" in result.error

    def test_unexpected_errors_become_failed_attempts(self, receiver, monkeypatch):
        def boom(*args, **kwargs):
            raise ValueError("odd")

        monkeypatch.setattr(net.http.client.HTTPConnection, "request", boom)
        assert net.post(f"http://{receiver}/", b"{}", {}).error == "ValueError: odd"

    @pytest.mark.parametrize(
        "ip",
        [
            "64:ff9b::a9fe:a9fe",  # NAT64 of 169.254.169.254
            "64:ff9b:1::1",
            "2002:a00:1::1",  # 6to4 of 10.0.0.1
            "::10.0.0.1",
            "2001:0:4136:e378:8000:63bf:3fff:fdd2",  # Teredo
            "fe80::1%eth0",
            "224.0.0.1",
        ],
    )
    def test_ipv6_wrappers_of_private_addresses_are_refused(self, ip):
        assert not net._allowed_ip(ip)

    def test_public_addresses_pass(self):
        assert net._allowed_ip("93.184.216.34")
        assert net._allowed_ip("64:ff9b::5db8:d822")  # NAT64 of a public address
        assert net._allowed_ip("2606:4700::1111")


@pytest.mark.django_db
class TestDeliveryEdges:
    def test_webhook_trouble_never_undoes_the_audited_change(self, owner, monkeypatch, caplog):
        add(owner)

        def boom(*args, **kwargs):
            raise RuntimeError("db trouble")

        monkeypatch.setattr(dispatch, "create", boom)
        response = owner.post("/api/projects/", {"name": "Apollo"}, format="json")
        assert response.status_code == 201
        assert AuditEvent.all_tenants.filter(action="project.created").exists()
        assert "Could not queue webhooks" in caplog.text

    def test_a_crashed_attempt_still_counts(self, owner, sent):
        hook = add(owner, events=["project.created"])
        endpoint = Endpoint.all_tenants.get(pk=hook["id"])
        delivery = dispatch.create(endpoint, "ping", {})
        Delivery.all_tenants.filter(pk=delivery.pk).update(attempts=dispatch.MAX_ATTEMPTS)
        assert dispatch.attempt(delivery.pk) is None
        assert tasks.retry_webhook_deliveries() == 0
        delivery.refresh_from_db()
        assert delivery.status == "failed" and sent.requests == []

    def test_turning_off_fails_what_is_pending(self, owner, sent):
        hook = add(owner, events=["project.created"])
        endpoint = Endpoint.all_tenants.get(pk=hook["id"])
        delivery = dispatch.create(endpoint, "ping", {})
        owner.patch(f"{HOOKS}{hook['id']}/", {"is_active": False}, format="json")
        delivery.refresh_from_db()
        assert delivery.status == "failed" and delivery.error == "The webhook was turned off."
        owner.patch(f"{HOOKS}{hook['id']}/", {"is_active": True}, format="json")
        assert tasks.retry_webhook_deliveries() == 0

    def test_nothing_goes_out_for_an_inactive_tenant(self, owner, acme, sent, on_commit):
        hook = add(owner, events=["project.created"])
        endpoint = Endpoint.all_tenants.get(pk=hook["id"])
        delivery = dispatch.create(endpoint, "ping", {})
        type(acme).objects.filter(pk=acme.pk).update(is_active=False)
        assert dispatch.attempt(delivery.pk) is None
        assert tasks.retry_webhook_deliveries() == 0
        acme.refresh_from_db()
        with on_commit():
            record(acme, Action.PROJECT_CREATED, data={})
        assert Delivery.all_tenants.count() == 1 and sent.requests == []

    def test_admin_turning_on_resets_failures(self, owner, rf):
        from django.contrib.admin.sites import site

        hook = add(owner, events=["project.created"])
        endpoint = Endpoint.all_tenants.get(pk=hook["id"])
        Endpoint.all_tenants.filter(pk=endpoint.pk).update(
            is_active=False, failure_streak=30, disabled_at=timezone.now()
        )
        endpoint.refresh_from_db()
        model_admin = site._registry[Endpoint]

        class Form:
            changed_data = ["is_active"]

        endpoint.is_active = True
        model_admin.save_model(rf.post("/"), endpoint, Form(), change=True)
        endpoint.refresh_from_db()
        assert endpoint.is_active and endpoint.failure_streak == 0 and endpoint.disabled_at is None
        pending = dispatch.create(endpoint, "ping", {})
        endpoint.is_active = False
        model_admin.save_model(rf.post("/"), endpoint, Form(), change=True)
        pending.refresh_from_db()
        assert pending.status == "failed"
