"""Development settings for SnackSales."""

from config.settings.base import *

DEBUG = True

# Simplified password validation for development
AUTH_PASSWORD_VALIDATORS: list[dict[str, str]] = []  # type: ignore[no-redef]
