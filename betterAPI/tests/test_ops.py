"""Liveness and readiness."""

import pytest
from django.core.cache import cache

pytestmark = pytest.mark.django_db


def test_liveness_needs_no_credentials(client):
    response = client.get("/health/")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_liveness_does_not_touch_the_database(client, django_assert_num_queries):
    """
    A liveness probe that fails when the database does will get every replica
    restarted during a database blip. It answers "is this process alive", and
    nothing else.
    """
    with django_assert_num_queries(0):
        assert client.get("/health/").status_code == 200


def test_readiness_reports_each_dependency(client):
    body = client.get("/health/ready/").json()

    assert body["status"] == "ok"
    assert set(body["checks"]) == {"database", "cache"}
    for check in body["checks"].values():
        assert check["ok"] is True
        assert check["latencyMs"] >= 0


def test_readiness_returns_503_when_a_dependency_is_down(client, monkeypatch):
    from ..views import ops

    def broken():
        raise ConnectionError("connection refused to 127.0.0.1:5432")

    monkeypatch.setattr(ops, "_check_database", broken)

    response = client.get("/health/ready/")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["checks"]["database"]["ok"] is False
    assert body["checks"]["cache"]["ok"] is True


def test_readiness_never_leaks_the_exception_message(client, monkeypatch):
    """
    Usually unauthenticated, and a database error quotes SQL, hostnames and
    connection strings. The class name is enough to page someone.
    """
    from ..views import ops

    secret = "password=hunter2 host=internal.db.example.com"

    def broken():
        raise ConnectionError(secret)

    monkeypatch.setattr(ops, "_check_database", broken)

    response = client.get("/health/ready/")

    assert secret not in response.content.decode()
    assert response.json()["checks"]["database"]["error"] == "ConnectionError"


def test_a_silently_dead_cache_is_reported(client, monkeypatch):
    """
    django-redis runs with IGNORE_EXCEPTIONS, so a dead Redis returns None
    rather than raising. A probe that only calls set() would report a healthy
    cache that is not there; this one round-trips.
    """
    monkeypatch.setattr(cache, "get", lambda *a, **k: None)

    response = client.get("/health/ready/")

    assert response.status_code == 503
    assert response.json()["checks"]["cache"]["ok"] is False
