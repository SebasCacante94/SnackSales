"""Test settings for SnackSales."""

from config.settings.base import *

DEBUG = False

# Use a separate database for tests
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env.str("POSTGRES_DB_TEST", default="snacksales_test"),  # type: ignore[misc]
        "USER": env.str("POSTGRES_USER", default="snacksales"),  # type: ignore[misc]
        "PASSWORD": env.str("POSTGRES_PASSWORD", default="snacksales-dev-password"),  # type: ignore[misc]
        "HOST": env.str("POSTGRES_HOST", default="localhost"),  # type: ignore[misc]
        "PORT": env.str("POSTGRES_PORT", default="5432"),  # type: ignore[misc]
    },
}

# Password validation disabled for faster test setup
AUTH_PASSWORD_VALIDATORS: list[dict[str, str]] = []

# Email backend for testing
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"

# Faster password hashing for tests
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.MD5PasswordHasher",
]
