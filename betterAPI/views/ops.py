"""
Operational endpoints.

`/health/` answers a different question from `/health/ready/`, and conflating
them is how a rolling deploy takes a service down: liveness says "this process
is running, do not restart it", readiness says "this process can serve
traffic, send it some". A load balancer that treats a failed dependency as a
dead process will kill every replica the moment the database blinks.
"""

import time

from django.core.cache import cache
from django.db import connection
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from .. import serializers


def _probe(name, check):
    """Run one dependency check and report how long it took."""
    started = time.perf_counter()
    try:
        check()
        ok, detail = True, None
    except Exception as exc:
        # The class name, never the message: a database error quotes SQL and
        # connection strings, and this endpoint is usually unauthenticated.
        ok, detail = False, type(exc).__name__
    return name, {
        "ok": ok,
        "latencyMs": round((time.perf_counter() - started) * 1000, 2),
        **({"error": detail} if detail else {}),
    }


def _check_database():
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
        cursor.fetchone()


def _check_cache():
    key = "sis:health:probe"
    cache.set(key, "1", 10)
    if cache.get(key) != "1":
        # django-redis is configured with IGNORE_EXCEPTIONS, so a dead Redis
        # returns None rather than raising. Without this round trip the probe
        # would report a healthy cache that is not there.
        raise RuntimeError("cache round trip failed")


@extend_schema(
    tags=["ops"],
    summary="Liveness",
    description=(
        "Is this process alive. Touches no dependency on purpose -- a health "
        "check that fails when the database does will get every replica "
        "restarted during a database blip."
    ),
    responses={200: serializers.LivenessSerializer},
    auth=[],
)
class HealthView(APIView):
    permission_classes = []
    authentication_classes = []

    def get(self, request):
        return Response({"status": "ok"}, status=status.HTTP_200_OK)


@extend_schema(
    tags=["ops"],
    summary="Readiness",
    description=(
        "Can this process serve traffic. Checks Postgres and Redis and "
        "returns 503 if either is unreachable, so a load balancer stops "
        "sending requests it cannot answer.\\n\\n"
        "Redis being down is degraded rather than fatal for the API itself -- "
        "the cache has a database fallback behind every read -- but it is "
        "worth reporting, and rate limiting stops being enforced without it."
    ),
    responses={200: serializers.ReadinessSerializer, 503: serializers.ReadinessSerializer},
    auth=[],
)
class ReadinessView(APIView):
    permission_classes = []
    authentication_classes = []

    def get(self, request):
        checks = dict(
            probe
            for probe in (
                _probe("database", _check_database),
                _probe("cache", _check_cache),
            )
        )
        healthy = all(check["ok"] for check in checks.values())
        return Response(
            {"status": "ok" if healthy else "degraded", "checks": checks},
            status=status.HTTP_200_OK if healthy else status.HTTP_503_SERVICE_UNAVAILABLE,
        )
