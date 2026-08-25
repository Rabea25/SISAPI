"""Structured logging and request ids."""

import json
import logging

import pytest

from ..observability import JsonFormatter, get_request_id

pytestmark = pytest.mark.django_db


def formatted(record):
    return json.loads(JsonFormatter().format(record))


def make_record(**extra):
    record = logging.LogRecord(
        "sisapi.test", logging.INFO, __file__, 1, "hello", (), None
    )
    for key, value in extra.items():
        setattr(record, key, value)
    return record


def test_a_log_line_is_one_json_object():
    payload = formatted(make_record(request_id="abc123"))

    assert payload["level"] == "INFO"
    assert payload["logger"] == "sisapi.test"
    assert payload["message"] == "hello"
    assert payload["requestId"] == "abc123"
    assert payload["timestamp"].endswith("Z")


def test_extra_fields_are_emitted():
    payload = formatted(make_record(request_id="x", status=404, durationMs=12.5))

    assert payload["status"] == 404
    assert payload["durationMs"] == 12.5


def test_an_unserialisable_extra_does_not_break_the_log_call():
    """
    A logging call is often the thing reporting a problem. It must not become
    the problem.
    """
    class Awkward:
        def __repr__(self):
            return "<awkward>"

    payload = formatted(make_record(request_id="x", thing=Awkward()))

    assert payload["thing"] == "<awkward>"


def test_exceptions_are_included():
    try:
        raise ValueError("boom")
    except ValueError:
        import sys

        record = logging.LogRecord(
            "sisapi.test", logging.ERROR, __file__, 1, "failed", (), sys.exc_info()
        )
    payload = formatted(record)

    assert "ValueError: boom" in payload["exception"]


# ---------------------------------------------------------------------------
# The middleware
# ---------------------------------------------------------------------------


def test_every_response_carries_a_request_id(client):
    response = client.get("/health/")

    assert response.headers["X-Request-ID"]
    assert len(response.headers["X-Request-ID"]) == 32


def test_two_requests_get_different_ids(client):
    first = client.get("/health/").headers["X-Request-ID"]
    second = client.get("/health/").headers["X-Request-ID"]

    assert first != second


def test_an_inbound_request_id_is_preserved(client):
    """
    A trace started at the load balancer should survive into these logs rather
    than restarting at the application boundary.
    """
    response = client.get("/health/", HTTP_X_REQUEST_ID="edge-trace-42")

    assert response.headers["X-Request-ID"] == "edge-trace-42"


@pytest.mark.parametrize(
    "hostile",
    [
        "id\r\nX-Injected: yes",       # header splitting
        "<script>alert(1)</script>",
        "'; DROP TABLE students;--",
        "id with spaces",
    ],
)
def test_a_hostile_request_id_is_replaced(client, hostile):
    """
    It arrives from the network and ends up both in a response header and in
    every log line for the request. Anything that is not plain
    alphanumeric-with-dashes is discarded rather than sanitised -- there is no
    legitimate trace id that needs a newline in it.
    """
    response = client.get("/health/", HTTP_X_REQUEST_ID=hostile)

    returned = response.headers["X-Request-ID"]
    assert returned != hostile
    assert len(returned) == 32
    assert returned.isalnum()


def test_a_valid_but_absurdly_long_id_is_truncated(client):
    """
    Bounded rather than rejected: the prefix is still useful for correlating,
    and the cap is what stops one header inflating every log line for the
    request.
    """
    response = client.get("/health/", HTTP_X_REQUEST_ID="a" * 500)

    returned = response.headers["X-Request-ID"]
    assert returned == "a" * 64


def test_the_request_id_is_available_to_application_code(client, caplog):
    with caplog.at_level(logging.INFO, logger="sisapi.request"):
        response = client.get("/health/")

    line = next(r for r in caplog.records if r.message == "request")
    assert line.status == 200
    assert line.path == "/health/"
    assert line.method == "GET"
    assert line.durationMs >= 0


def test_the_context_is_cleared_between_requests(client):
    client.get("/health/")
    assert get_request_id() == "-"
