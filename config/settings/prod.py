"""Production settings for SnackSales.

This module is deliberately strict. It is not a convenience wrapper around
``base.py``: it refuses to start with development credentials, a console mailer,
wildcard hosts or an insecure production mode. Local verification of the
production stack uses ``DEPLOYMENT_ENV=local-production-test``; a real
deployment must use ``production`` and HTTPS.
"""

from django.core.exceptions import ImproperlyConfigured

from apps.company.naming import normalize_company_name
from config.settings.base import *
from config.settings.base import COMPRESSED_STATICFILES_STORAGE, env

# ---------------------------------------------------------------------------
# Deployment mode and secret material
# ---------------------------------------------------------------------------

DEPLOYMENT_ENV = env.str("DEPLOYMENT_ENV", default="")
if DEPLOYMENT_ENV not in {"production", "local-production-test"}:
    raise ImproperlyConfigured(
        "DEPLOYMENT_ENV must be either 'production' or 'local-production-test'."
    )

# A development .env can set DEBUG=True; production settings never honour it.
DEBUG = False

SECRET_KEY = str(env("SECRET_KEY"))
if (
    not SECRET_KEY
    or len(SECRET_KEY) < 50
    or SECRET_KEY == "dev-only-change-me"
    or SECRET_KEY.startswith("django-insecure-")
):
    raise ImproperlyConfigured(
        "SECRET_KEY must be a generated value of at least 50 characters; "
        "the development placeholder is not accepted in production."
    )

# ---------------------------------------------------------------------------
# Hosts and HTTPS
# ---------------------------------------------------------------------------

ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=[])
if not ALLOWED_HOSTS:
    raise ImproperlyConfigured("ALLOWED_HOSTS must be set explicitly.")
if any(not host.strip() or host.strip() == "*" for host in ALLOWED_HOSTS):
    raise ImproperlyConfigured(
        "ALLOWED_HOSTS must list explicit hosts; '*' is not allowed."
    )

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]"}
if DEPLOYMENT_ENV == "production" and all(
    host.strip() in _LOCAL_HOSTS for host in ALLOWED_HOSTS
):
    raise ImproperlyConfigured(
        "A production deployment cannot use only local hosts in ALLOWED_HOSTS."
    )

HTTPS_ENABLED = env.bool("HTTPS_ENABLED", default=False)
TRUST_X_FORWARDED_PROTO = env.bool("TRUST_X_FORWARDED_PROTO", default=False)

if DEPLOYMENT_ENV == "production" and not HTTPS_ENABLED:
    raise ImproperlyConfigured(
        "HTTPS_ENABLED must be true for DEPLOYMENT_ENV=production."
    )

SECURE_SSL_REDIRECT = HTTPS_ENABLED
SESSION_COOKIE_SECURE = HTTPS_ENABLED
CSRF_COOKIE_SECURE = HTTPS_ENABLED

SECURE_HSTS_SECONDS = env.int("SECURE_HSTS_SECONDS", default=0)
if DEPLOYMENT_ENV == "production" and SECURE_HSTS_SECONDS <= 0:
    raise ImproperlyConfigured(
        "SECURE_HSTS_SECONDS must be greater than zero in production."
    )

SECURE_PROXY_SSL_HEADER = (
    ("HTTP_X_FORWARDED_PROTO", "https") if TRUST_X_FORWARDED_PROTO else None
)

CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])
for origin in CSRF_TRUSTED_ORIGINS:
    if not origin.startswith("https://"):
        raise ImproperlyConfigured(
            "CSRF_TRUSTED_ORIGINS entries must use https:// in production."
        )

SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
SECURE_REFERRER_POLICY = "same-origin"
# These two depend on the domain inventory and on a deliberate preload
# decision; they stay disabled until the deployment provides that information.
# `check --deploy` therefore reports W005/W021 as expected, documented warnings
# in a production-HTTPS run, not as hidden failures.
SECURE_HSTS_INCLUDE_SUBDOMAINS = False
SECURE_HSTS_PRELOAD = False

# ---------------------------------------------------------------------------
# Company identity
# ---------------------------------------------------------------------------

_COMPANY_NAME = env.str("COMPANY_NAME", default="").strip()
if not _COMPANY_NAME:
    raise ImproperlyConfigured(
        "COMPANY_NAME must be set explicitly; the technical project name is "
        "not the commercial identity."
    )
COMPANY_NAME = normalize_company_name(_COMPANY_NAME)

# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

_DATABASE = DATABASES["default"]
if _DATABASE.get("ENGINE") != "django.db.backends.postgresql":
    raise ImproperlyConfigured(
        "Production requires PostgreSQL; set DATABASE_URL or POSTGRES_*."
    )
if not _DATABASE.get("NAME"):
    raise ImproperlyConfigured("The production database name must be set.")

CONN_MAX_AGE = env.int("CONN_MAX_AGE", default=60)
_DATABASE["CONN_MAX_AGE"] = CONN_MAX_AGE

# With a non-zero CONN_MAX_AGE a pooled connection can outlive a database
# restart. Django validates it before reuse when this is on and transparently
# opens a fresh one, so a transient PostgreSQL restart does not surface as an
# application error. The connection parameters (CONN_MAX_AGE, host, port) are
# deliberately unchanged.
CONN_HEALTH_CHECKS = True

# ---------------------------------------------------------------------------
# Email
# ---------------------------------------------------------------------------

SMTP_HOST = env.str("SMTP_HOST", default="").strip()
if not SMTP_HOST:
    raise ImproperlyConfigured("SMTP_HOST must be set in production.")

DEFAULT_FROM_EMAIL = env.str("DEFAULT_FROM_EMAIL", default="").strip()
if not DEFAULT_FROM_EMAIL:
    raise ImproperlyConfigured("DEFAULT_FROM_EMAIL must be set in production.")

MAILERS = {
    "default": {
        "BACKEND": "django.core.mail.backends.smtp.EmailBackend",
        "OPTIONS": {
            "host": SMTP_HOST,
            "port": env.int("SMTP_PORT", default=587),
            "username": env.str("SMTP_USERNAME", default=""),
            "password": env.str("SMTP_PASSWORD", default=""),
            "use_tls": env.bool("SMTP_USE_TLS", default=True),
        },
    },
}

# ---------------------------------------------------------------------------
# Static files
# ---------------------------------------------------------------------------

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": COMPRESSED_STATICFILES_STORAGE},
}
WHITENOISE_KEEP_ONLY_HASHED_FILES = True
