"""
Settings for the test suite.

Two deliberate differences from dev, both about speed rather than behaviour:
Django's real password hasher is slow *by design* (PBKDF2, ~100ms a call), and
the cache is local rather than Redis so the suite has one fewer service to
depend on. Everything else -- Postgres included -- is the real thing, because
the concurrency test is meaningless against a database that serialises writes.
"""

from .dev import *  # noqa: F401,F403

# ~100ms -> ~0ms per set_password / check_password call.
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "sisapi-tests",
    }
}

DEBUG = False
