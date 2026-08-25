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
    # Stores revoked refresh tokens. Required for logout to actually revoke
    # anything rather than just deleting the token client-side.
    "rest_framework_simplejwt.token_blacklist",
    "corsheaders",
    "drf_spectacular",
    "betterAPI",
]

MIDDLEWARE = [
    # First, so every later line -- including anything the security middleware
    # rejects -- carries a request id.
    "betterAPI.observability.RequestLogMiddleware",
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

AUTH_USER_MODEL = "betterAPI.User"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
        # A forced first-password change is only forced if it is enforced
        # globally; per-view opt-in means any view that forgets it is a way
        # around it. The change-password endpoint opts out explicitly.
        "betterAPI.permissions.PasswordChangeNotPending",
    ],
    # One error shape for the whole API, and internal exception text never
    # reaches a client. See betterAPI/exceptions.py.
    "EXCEPTION_HANDLER": "betterAPI.exceptions.exception_handler",
    # Every list endpoint used to return the entire table.
    "DEFAULT_PAGINATION_CLASS": "betterAPI.pagination.DefaultPagination",
    "PAGE_SIZE": 50,
    # The schema is generated from the serializers rather than maintained by
    # hand. A hand-written document drifts the first time nobody updates it;
    # a generated one cannot describe a field that does not exist.
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    # Without these, DRF resolves rate=None and allow_request() returns True
    # immediately -- the throttle classes on every view were decorative. The
    # counters live in the default cache, which is Redis, so they are shared
    # across gunicorn workers rather than counted separately in each one.
    "DEFAULT_THROTTLE_RATES": {
        "anon": env("THROTTLE_ANON", default="60/min"),
        "user": env("THROTTLE_USER", default="240/min"),
        # Per username, not per IP -- see betterAPI/throttling.py.
        "login": env("THROTTLE_LOGIN", default="10/min"),
        "registration": env("THROTTLE_REGISTRATION", default="30/min"),
    },
}

SIMPLE_JWT = {
    # 15 minutes, not an hour. An access token cannot be revoked -- it is valid
    # until it expires, whatever happens to the account -- so its lifetime is
    # the window an leaked token stays useful. Refresh tokens can be revoked,
    # so they carry the longer life.
    "ACCESS_TOKEN_LIFETIME": timedelta(
        minutes=env.int("ACCESS_TOKEN_LIFETIME_MINUTES", default=15)
    ),
    "REFRESH_TOKEN_LIFETIME": timedelta(
        days=env.int("REFRESH_TOKEN_LIFETIME_DAYS", default=1)
    ),
    "ROTATE_REFRESH_TOKENS": True,
    # Without this, rotation issues a new refresh token but the old one keeps
    # working -- so logout, and rotation itself, revoke nothing.
    "BLACKLIST_AFTER_ROTATION": True,
    "TOKEN_OBTAIN_SERIALIZER": "betterAPI.serializers.LoginSerializer",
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


# --- OpenAPI ---

SPECTACULAR_SETTINGS = {
    "TITLE": "SISAPI",
    "DESCRIPTION": (
        "University Student Information System. Course registration, grade "
        "entry, transcripts and timetables.\n\n"
        "All request and response bodies are camelCase. Errors share one "
        "envelope: `{\"error\": {\"code\", \"message\", \"details\"}}`, "
        "where `code` is stable and machine-readable."
    ),
    "VERSION": "2.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    "SCHEMA_PATH_PREFIX": "/",
    "SORT_OPERATIONS": False,
    # Course.type and Educator.type are different enumerations that happen to
    # share a field name; without this they collide into "TypeB0fEnum".
    "ENUM_NAME_OVERRIDES": {
        "CourseTypeEnum": "betterAPI.models.Course.TYPE_CHOICES",
        "EducatorTypeEnum": "betterAPI.models.Educator.TYPE_CHOICES",
    },
    "TAGS": [
        {"name": "auth", "description": "Tokens, accounts and passwords."},
        {"name": "student", "description": "The student's own record."},
        {"name": "educator", "description": "Teaching, rosters and grade entry."},
        {"name": "admin", "description": "Administrative CRUD. Staff only."},
        {"name": "ops", "description": "Health and readiness."},
    ],
}


# --- logging ---
#
# One JSON object per line. Prose logs are readable when you are watching one
# process and unusable across forty gunicorn workers interleaving output; a log
# store can index fields, and `requestId` ties every line from one request
# together. See betterAPI/observability.py.

LOG_LEVEL = env("LOG_LEVEL", default="INFO")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {
        "request_id": {"()": "betterAPI.observability.RequestIdFilter"},
    },
    "formatters": {
        "json": {"()": "betterAPI.observability.JsonFormatter"},
        "console": {
            "format": "{levelname} {name} [{request_id}] {message}",
            "style": "{",
        },
    },
    "handlers": {
        "stdout": {
            "class": "logging.StreamHandler",
            "filters": ["request_id"],
            "formatter": env("LOG_FORMAT", default="json"),
        },
    },
    "root": {"handlers": ["stdout"], "level": LOG_LEVEL},
    "loggers": {
        # Request lines come from the middleware, which records status and
        # duration. Django's own server log would duplicate them.
        "django.server": {"handlers": [], "propagate": False},
        "django.request": {"level": "ERROR", "propagate": True},
        "sisapi": {"level": LOG_LEVEL, "propagate": True},
    },
}
