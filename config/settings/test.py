"""Test settings for SnackSales."""

from config.settings.base import *

DEBUG = False

# Use a separate database for tests
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env.str("POSTGRES_DB_TEST", default="snacksales_test"),
        "USER": env.str("POSTGRES_USER", default="snacksales"),
        "PASSWORD": env.str("POSTGRES_PASSWORD", default="snacksales-dev-password"),
        "HOST": env.str("POSTGRES_HOST", default="localhost"),
        "PORT": env.str("POSTGRES_PORT", default="5432"),
    },
}

# Password validation disabled for faster test setup
AUTH_PASSWORD_VALIDATORS: list[dict[str, str]] = []

# Faster password hashing for tests
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.MD5PasswordHasher",
]
