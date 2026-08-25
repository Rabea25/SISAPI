"""
Rate limiting.

Throttle classes were attached to views from the beginning, and none of them
did anything: with no `DEFAULT_THROTTLE_RATES` in settings DRF resolves
`rate = None`, and `SimpleRateThrottle.allow_request()` returns True
immediately when the rate is None. Every endpoint advertised a limit it did
not have.

Two things make it real: rates that exist, and a shared counter. The counter
lives in Redis via the default cache. Local-memory throttling breaks the moment
gunicorn forks a second worker -- each process keeps its own tally, so a limit
of 60/min becomes 60 per worker per minute, and the number you thought you
configured is silently multiplied by the worker count.
"""

from rest_framework.throttling import AnonRateThrottle, SimpleRateThrottle, UserRateThrottle

__all__ = ["AnonRateThrottle", "UserRateThrottle", "LoginRateThrottle", "RegistrationRateThrottle"]


class LoginRateThrottle(SimpleRateThrottle):
    """
    Bounds password guessing against a single account.

    Keyed on the submitted username rather than the caller's IP, deliberately.
    An IP key would rate-limit *the wrong thing* here: the load-test harness
    logs in 300 distinct students from one host, which is indistinguishable
    from an attack by IP and obviously fine by account. Per-IP limiting is
    still worth having against username enumeration -- it belongs at the
    reverse proxy, where it can be applied before a request costs a worker,
    and this project puts nginx in front later.
    """

    scope = "login"

    def get_cache_key(self, request, view):
        username = request.data.get("username") if hasattr(request, "data") else None
        if not isinstance(username, str) or not username.strip():
            # Nothing to key on -- a malformed body. The serializer will reject
            # it; there is no account to protect.
            return None
        return self.cache_format % {
            "scope": self.scope,
            "ident": username.strip().lower(),
        }


class RegistrationRateThrottle(UserRateThrottle):
    """
    The registration endpoint is the most expensive write in the system and the
    one under real contention. A per-student ceiling keeps a stuck client
    retrying in a loop from consuming the capacity everyone else is queueing
    for.
    """

    scope = "registration"
