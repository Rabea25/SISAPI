"""
Settings shared by every environment.

Anything environment-specific (SECRET_KEY, DEBUG, ALLOWED_HOSTS, DATABASES,
CORS) lives in dev.py / prod.py, not here. This module must be safe to import
in any context and must never contain a secret.
"""

from datetime import timedelta
from pathlib import Path

import environ

# API/settings/base.py -> API/settings -> API -> <project root>
BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env()

# Optional: a local .env file, never committed (see .gitignore / .env.example).
_env_file = BASE_DIR / ".env"
if _env_file.exists():
    env.read_env(str(_env_file))


# --- applications ---

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "corsheaders",
    "betterAPI",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "API.urls"
WSGI_APPLICATION = "API.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]


# --- auth ---

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]


# --- i18n ---

LANGUAGE_CODE = "en-us"
TIME_ZONE = env("TIME_ZONE", default="UTC")
USE_I18N = True
USE_TZ = True


# --- static ---

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"


# --- DRF ---

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    # NOTE: throttle classes are attached to views but no DEFAULT_THROTTLE_RATES
    # is set, so DRF resolves rate=None and allow_request() always returns True.
    # Throttling is currently inert. Fixed in the performance pass, together
    # with moving the throttle backend to Redis so counters are shared across
    # gunicorn workers.
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(
        minutes=env.int("ACCESS_TOKEN_LIFETIME_MINUTES", default=60)
    ),
    "REFRESH_TOKEN_LIFETIME": timedelta(
        days=env.int("REFRESH_TOKEN_LIFETIME_DAYS", default=1)
    ),
    "ROTATE_REFRESH_TOKENS": True,
}


# --- cache ---

# Wired up so the connection is proven; nothing reads from it yet.
# The performance pass adds the cached payloads (available-registrations,
# GlobalSettings) and moves DRF's throttle counters here — local-memory
# throttling silently breaks as soon as gunicorn forks a second worker,
# because each process then keeps its own private counter.
CACHES = {
    "default": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": env("REDIS_URL", default="redis://127.0.0.1:6379/0"),
        "OPTIONS": {
            "CLIENT_CLASS": "django_redis.client.DefaultClient",
            # A dead Redis must not take the API down with it. The cache is an
            # optimisation; every read has a database fallback behind it.
            "IGNORE_EXCEPTIONS": True,
        },
        "KEY_PREFIX": "sisapi",
    }
}

DJANGO_REDIS_IGNORE_EXCEPTIONS = True
