"""Base settings for SnackSales.

Shared across all environments. Environment-specific values are read
from environment variables via django-environ.
"""

from pathlib import Path

import environ

from apps.accounts.password_policy import PASSWORD_VALIDATORS
from apps.company.naming import DEFAULT_COMPANY_NAME, normalize_company_name

env = environ.Env()

BASE_DIR = Path(__file__).resolve().parent.parent.parent

# Read .env file if it exists (useful for local development outside Docker)
env_file = BASE_DIR / ".env"
if env_file.is_file():
    env.read_env(str(env_file))

# Security
SECRET_KEY = env("SECRET_KEY")  # pyright: ignore[reportArgumentType]
DEBUG = env.bool("DEBUG", default=False)
ALLOWED_HOSTS: list[str] = env.list("ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])  # pyright: ignore[reportArgumentType]

# Application definition
INSTALLED_APPS = [
    "config.admin.SnackSalesAdminConfig",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Third-party
    "django_htmx",
    # Local apps (scaffolded in ticket 01)
    "core",
    "apps.accounts",
    "apps.customers",
    "apps.products",
    "apps.pricing",
    "apps.sales",
    "apps.reports",
    "apps.audit",
    "apps.inventory",
    "apps.company",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.accounts.middleware.SuperuserBusinessRouteMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django_htmx.middleware.HtmxMiddleware",
    # ADR 0022: an anonymous htmx request is answered with 200 + HX-Redirect
    # to the login instead of swapping the login page into a fragment. It runs
    # after authentication (reads the principal) and messages (queues the
    # expired-session notice).
    "apps.accounts.middleware.HtmxLoginRedirectMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.sales.context_processors.sale_cart_indicator",
                "apps.company.context_processors.company_identity_context",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# Database
# A provider may hand over a single DATABASE_URL. In that case the individual
# POSTGRES_* variables (and their required password) must not be evaluated.
DATABASE_URL = env.str("DATABASE_URL", default="")
if DATABASE_URL:
    DATABASES = {"default": env.db_url_config(DATABASE_URL)}
else:
    DATABASES = {
        "default": env.db_url_config(
            f"postgres://{env.str('POSTGRES_USER', 'snacksales')}:"
            f"{env.str('POSTGRES_PASSWORD')}@"
            f"{env.str('POSTGRES_HOST', 'localhost')}:"
            f"{env.str('POSTGRES_PORT', '5432')}/"
            f"{env.str('POSTGRES_DB', 'snacksales')}"
        ),
    }

# Password validation (NIST SP 800-63B-4 / OWASP)
# The policy lives in one leaf module so settings and the tests that exercise
# the reset screen cannot drift. NumericPasswordValidator is deliberately
# absent: a long, unpredictable numeric password is valid under NIST, while
# the repetition validator still rejects obvious numeric sequences.
AUTH_PASSWORD_VALIDATORS = PASSWORD_VALIDATORS

# Company identity (ADR 0019)
# The commercial name is deployment configuration, not Sale data. It is
# normalized here so an invalid value fails at startup instead of rendering an
# empty header later; templates read the company_identity() composition point.
COMPANY_NAME = normalize_company_name(
    env.str("COMPANY_NAME", default=DEFAULT_COMPANY_NAME)
)

# Custom User model
AUTH_USER_MODEL = "accounts.User"

# Authentication entry point (ADR 0022)
# The central destination for every native ``login_required`` and
# ``LoginRequiredMixin`` redirect that does not set ``login_url`` itself - the
# thirteen protected views that relied on Django's default. The custom login
# view is the only real login route; without this setting Django's default
# ``/accounts/login/`` is unrouted and those views would send the principal to
# a 404.
LOGIN_URL = "accounts:login"

# CSRF failure page (ADR 0022, ticket 08)
# The custom view renders the same standalone Spanish document as the other
# error pages, without the technical ``reason`` and without the ORM, and marks
# an htmx rejection with ``X-CSRF-Failed`` so the global layer reloads instead
# of swapping the page into a fragment. Django's default view would render the
# reason and read the company identity through the request.
CSRF_FAILURE_VIEW = "config.error_pages.csrf_failure"

# Internationalization
LANGUAGE_CODE = "es-co"
TIME_ZONE = "America/Bogota"
USE_I18N = True
USE_TZ = True

# Static files
# Shared by prod.py and build.py so the manifest/gzip storage cannot drift
# between what the image is built with and what the runtime expects.
COMPRESSED_STATICFILES_STORAGE = (
    "whitenoise.storage.CompressedManifestStaticFilesStorage"
)
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]

# Media files
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

# Default primary key field type
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Email (Django 6.1 MAILERS)
# The DEFAULT mailer is the one `send_mail`, `EmailMultiAlternatives.send()`
# and PasswordResetForm actually use. There is deliberately no parallel
# "smtp" alias: an entry that nobody consumes only pretends to control mail.
SMTP_OPTIONS: dict[str, object] = {
    "host": env.str("SMTP_HOST", default=""),
    "port": env.int("SMTP_PORT", default=587),
    "username": env.str("SMTP_USERNAME", default=""),
    "password": env.str("SMTP_PASSWORD", default=""),
    "use_tls": env.bool("SMTP_USE_TLS", default=True),
}
MAILERS_DEFAULT_BACKEND = env.str(
    "MAILERS_DEFAULT_BACKEND",
    default="django.core.mail.backends.console.EmailBackend",
)
MAILERS: dict[str, dict[str, object]] = {
    "default": {"BACKEND": MAILERS_DEFAULT_BACKEND},
}
# The console backend does not accept SMTP options; only attach them when the
# configured backend is actually the SMTP one.
if MAILERS_DEFAULT_BACKEND == "django.core.mail.backends.smtp.EmailBackend":
    MAILERS["default"]["OPTIONS"] = SMTP_OPTIONS
DEFAULT_FROM_EMAIL = env.str("DEFAULT_FROM_EMAIL", default="no-reply@snacksales.local")

# Sessions
SESSION_COOKIE_AGE = env.int("SESSION_COOKIE_AGE_SECONDS", default=1209600)

# Logging
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "{levelname} {asctime} {module} {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "verbose",
        },
    },
    "root": {
        "handlers": ["console"],
        "level": "INFO",
    },
}
