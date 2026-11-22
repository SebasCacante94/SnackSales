"""Test settings for SnackSales."""

from config.settings.base import *

DEBUG = False

# Use a separate database for tests
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env.str("POSTGRES_DB_TEST", default="snacksales_test"),
        "USER": env.str("POSTGRES_USER", default="snacksales"),
        "PASSWORD": env.str("POSTGRES_PASSWORD"),
        "HOST": env.str("POSTGRES_HOST", default="localhost"),
        "PORT": env.str("POSTGRES_PORT", default="5432"),
    },
}

# Tests run the real password policy. Skipping validation here would let the
# reset and profile forms pass with a password the production deployment
# rejects; the per-test override pattern remains available for a test that
# needs to isolate one validator.
#
# Faster password hashing for tests. This is a test-only speed choice; the
# production settings use Django's default strong hashers.
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.MD5PasswordHasher",
]
