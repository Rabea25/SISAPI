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

CORS_ALLOWED_ORIGINS = env.list(
    "CORS_ALLOWED_ORIGINS",
    default=["http://127.0.0.1:3000", "http://localhost:3000"],
)
