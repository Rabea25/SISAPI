"""Local development settings."""

from .base import *  # noqa: F401,F403
from .base import env, BASE_DIR

DEBUG = env.bool("DEBUG", default=True)

# Convenience only: in dev a missing SECRET_KEY is generated rather than fatal.
# prod.py deliberately does the opposite.
SECRET_KEY = env("SECRET_KEY", default=None)
if not SECRET_KEY:
    from django.core.management.utils import get_random_secret_key
    SECRET_KEY = get_random_secret_key()

ALLOWED_HOSTS = env.list(
    "ALLOWED_HOSTS",
    default=["localhost", "127.0.0.1", "[::1]", "testserver"],
)

DATABASES = {
    "default": env.db_url("DATABASE_URL", default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}")
}

# Persistent database connections. With CONN_MAX_AGE at its default of 0,
# Django opens a TCP connection to Postgres, authenticates, and tears it down
# again for *every request* -- work that is invisible in a query profile
# because it is not a query. Reusing the connection removes it from the hot
# path. The ceiling is real, though: every gunicorn worker holds one open, so
# workers must stay under the server's max_connections (see gunicorn.conf.py).
DATABASES["default"]["CONN_MAX_AGE"] = env.int("CONN_MAX_AGE", default=60)
DATABASES["default"]["CONN_HEALTH_CHECKS"] = True


CORS_ALLOWED_ORIGINS = env.list(
    "CORS_ALLOWED_ORIGINS",
    default=["http://127.0.0.1:3000", "http://localhost:3000"],
)
