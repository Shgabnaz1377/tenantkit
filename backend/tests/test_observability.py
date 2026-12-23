import logging

import pytest

from config.observability import RequestContextFilter, get_request_id
from tenancy.context import tenant_context


@pytest.mark.django_db
class TestRequestId:
    def test_generated_when_missing(self, api):
        response = api.get("/api/health/")
        assert len(response["X-Request-ID"]) == 32

    def test_safe_incoming_id_is_kept(self, api):
        response = api.get("/api/health/", HTTP_X_REQUEST_ID="lb-1234abcd")
        assert response["X-Request-ID"] == "lb-1234abcd"

    @pytest.mark.parametrize("bad", ["short", "has space in it", "x" * 65, "evil\r\ninjected"])
    def test_unsafe_incoming_id_is_replaced(self, api, bad):
        response = api.get("/api/health/", HTTP_X_REQUEST_ID=bad)
        assert response["X-Request-ID"] != bad
        assert len(response["X-Request-ID"]) == 32

    def test_error_responses_carry_the_id_too(self, api):
        response = api.get("/api/projects/", HTTP_X_REQUEST_ID="trace-0001")
        assert response.status_code == 401
        assert response["X-Request-ID"] == "trace-0001"

    def test_id_does_not_leak_past_the_request(self, api):
        api.get("/api/health/")
        assert get_request_id() is None


def test_log_records_get_request_and_tenant(acme):
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "hello", None, None)
    RequestContextFilter().filter(record)
    assert (record.request_id, record.tenant) == ("-", "-")
    with tenant_context(acme):
        RequestContextFilter().filter(record)
    assert record.tenant == "acme"
