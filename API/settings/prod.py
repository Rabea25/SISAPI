"""
Production settings.

Everything security-sensitive is required from the environment with no default,
so a misconfigured deploy fails at startup instead of silently running insecure.
"""

from .base import *  # noqa: F401,F403
from .base import env

DEBUG = False

# No default: ImproperlyConfigured at import time if unset.
SECRET_KEY = env("SECRET_KEY")
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS")
DATABASES = {"default": env.db_url("DATABASE_URL")}

# Persistent database connections. With CONN_MAX_AGE at its default of 0,
# Django opens a TCP connection to Postgres, authenticates, and tears it down
# again for *every request* -- work that is invisible in a query profile
# because it is not a query. Reusing the connection removes it from the hot
# path. The ceiling is real, though: every gunicorn worker holds one open, so
# workers must stay under the server's max_connections (see gunicorn.conf.py).
DATABASES["default"]["CONN_MAX_AGE"] = env.int("CONN_MAX_AGE", default=60)
DATABASES["default"]["CONN_HEALTH_CHECKS"] = True

CORS_ALLOWED_ORIGINS = env.list("CORS_ALLOWED_ORIGINS", default=[])

# --- transport security ---
SECURE_SSL_REDIRECT = env.bool("SECURE_SSL_REDIRECT", default=True)
SECURE_HSTS_SECONDS = env.int("SECURE_HSTS_SECONDS", default=31536000)  # 1 year
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True

# Behind a reverse proxy that terminates TLS (nginx), Django must be
# told how to recognise an originally-HTTPS request or SECURE_SSL_REDIRECT loops.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# --- cookies ---
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SESSION_COOKIE_HTTPONLY = True

# --- misc hardening ---
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
SECURE_REFERRER_POLICY = "same-origin"
