"""Development settings for SnackSales."""

from config.settings.base import *

DEBUG = True

# Django Debug Toolbar
INSTALLED_APPS += ["debug_toolbar"]

# Insert before WhiteNoiseMiddleware (position 1 in base.py)
MIDDLEWARE.insert(1, "debug_toolbar.middleware.DebugToolbarMiddleware")

INTERNAL_IPS = ["127.0.0.1"]

# Simplified password validation for development
AUTH_PASSWORD_VALIDATORS: list[dict[str, str]] = []
