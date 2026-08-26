"""Development settings for SnackSales."""

from config.settings.base import *

DEBUG = True

# More permissive CORS for local development
ALLOWED_HOSTS = ["*"]

# Simplified password validation for development
AUTH_PASSWORD_VALIDATORS: list[dict[str, str]] = []

# Django debug toolbar (when installed)
try:
    import debug_toolbar  # noqa: F401

    INSTALLED_APPS += ["debug_toolbar"]  # type: ignore[misc]
    MIDDLEWARE.insert(0, "debug_toolbar.middleware.DebugToolbarMiddleware")  # type: ignore[misc]
    INTERNAL_IPS = ["127.0.0.1"]
except ImportError:
    pass
