"""Production settings contracts, validated in isolated subprocesses.

The suite's own settings remain ``config.settings.test``. These tests never
import ``prod.py`` into the test process: they launch a clean interpreter so a
production setting cannot leak into development or test behaviour, and they
patch ``read_env`` so a local ``.env`` cannot mask the values under test.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

import pytest

BASE_DIR = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.unit

_ENV_KEYS = (
    "ALLOWED_HOSTS",
    "COMPANY_NAME",
    "CONN_MAX_AGE",
    "CSRF_TRUSTED_ORIGINS",
    "DATABASE_URL",
    "DEBUG",
    "DEFAULT_FROM_EMAIL",
    "DEPLOYMENT_ENV",
    "DJANGO_SETTINGS_MODULE",
    "HTTPS_ENABLED",
    "MAILERS_DEFAULT_BACKEND",
    "POSTGRES_DB",
    "POSTGRES_HOST",
    "POSTGRES_PASSWORD",
    "POSTGRES_PORT",
    "POSTGRES_USER",
    "SECRET_KEY",
    "SECURE_HSTS_SECONDS",
    "SMTP_HOST",
    "SMTP_PASSWORD",
    "SMTP_PORT",
    "SMTP_USERNAME",
    "SMTP_USE_TLS",
    "STATIC_BUILD",
    "TRUST_X_FORWARDED_PROTO",
)

_TEST_SECRET = "test-only-" + "0123456789abcdef" * 4

_INSPECT_PROD = """
import environ
environ.Env.read_env = lambda *args, **kwargs: None
import json
import config.settings.prod as s
print(json.dumps({
    "debug": s.DEBUG,
    "deployment_env": s.DEPLOYMENT_ENV,
    "allowed_hosts": s.ALLOWED_HOSTS,
    "static_storage": s.STORAGES["staticfiles"]["BACKEND"],
    "keep_hashed": s.WHITENOISE_KEEP_ONLY_HASHED_FILES,
    "mailer_backend": s.MAILERS["default"]["BACKEND"],
    "mailer_host": s.MAILERS["default"].get("OPTIONS", {}).get("host"),
    "mailer_use_tls": s.MAILERS["default"].get("OPTIONS", {}).get("use_tls"),
    "secure_ssl_redirect": s.SECURE_SSL_REDIRECT,
    "session_cookie_secure": s.SESSION_COOKIE_SECURE,
    "csrf_cookie_secure": s.CSRF_COOKIE_SECURE,
    "hsts": s.SECURE_HSTS_SECONDS,
    "proxy_header": (
        list(s.SECURE_PROXY_SSL_HEADER)
        if s.SECURE_PROXY_SSL_HEADER
        else None
    ),
    "company_name": s.COMPANY_NAME,
    "db_engine": s.DATABASES["default"]["ENGINE"],
    "db_name": s.DATABASES["default"].get("NAME"),
    "conn_max_age": s.CONN_MAX_AGE,
    "conn_health_checks": s.CONN_HEALTH_CHECKS,
}))
"""

_INSPECT_BUILD = """
import environ
environ.Env.read_env = lambda *args, **kwargs: None
import json
import sys
sys.argv = ["manage.py", "collectstatic"]
import config.settings.build as s
print(json.dumps({
    "debug": s.DEBUG,
    "db_engine": s.DATABASES["default"]["ENGINE"],
    "static_storage": s.STORAGES["staticfiles"]["BACKEND"],
    "keep_hashed": s.WHITENOISE_KEEP_ONLY_HASHED_FILES,
}))
"""


def _clean_environment() -> dict[str, str]:
    env = os.environ.copy()
    for key in _ENV_KEYS:
        env.pop(key, None)
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _run(code: str, overrides: dict[str, str]) -> subprocess.CompletedProcess[str]:
    env = _clean_environment()
    env.update(overrides)
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=BASE_DIR,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def _inspect(code: str, overrides: dict[str, str]) -> dict[str, Any]:
    result = _run(code, overrides)
    assert result.returncode == 0, result.stderr
    return cast(dict[str, Any], json.loads(result.stdout))


def _local_env() -> dict[str, str]:
    return {
        "DEPLOYMENT_ENV": "local-production-test",
        "SECRET_KEY": _TEST_SECRET,
        "DEBUG": "True",
        "ALLOWED_HOSTS": "localhost,127.0.0.1",
        "COMPANY_NAME": "Snacksales",
        "POSTGRES_DB": "snacksales",
        "POSTGRES_USER": "snacksales",
        "POSTGRES_PASSWORD": "test-password",
        "POSTGRES_HOST": "db",
        "POSTGRES_PORT": "5432",
        "SMTP_HOST": "localhost",
        "SMTP_PORT": "1025",
        "SMTP_USERNAME": "",
        "SMTP_PASSWORD": "",
        "SMTP_USE_TLS": "False",
        "DEFAULT_FROM_EMAIL": "no-reply@localhost",
        "HTTPS_ENABLED": "False",
        "TRUST_X_FORWARDED_PROTO": "False",
        "SECURE_HSTS_SECONDS": "0",
        "CSRF_TRUSTED_ORIGINS": "",
        "CONN_MAX_AGE": "60",
    }


def _production_env() -> dict[str, str]:
    env = _local_env()
    env.update(
        {
            "DEPLOYMENT_ENV": "production",
            "ALLOWED_HOSTS": "example.com",
            "HTTPS_ENABLED": "True",
            "TRUST_X_FORWARDED_PROTO": "False",
            "SECURE_HSTS_SECONDS": "3600",
            "CSRF_TRUSTED_ORIGINS": "https://example.com",
        }
    )
    return env


def test_local_production_test_forces_debug_off_and_uses_smtp_manifest() -> None:
    data = _inspect(_INSPECT_PROD, _local_env())

    assert data["debug"] is False
    assert data["deployment_env"] == "local-production-test"
    assert data["static_storage"] == (
        "whitenoise.storage.CompressedManifestStaticFilesStorage"
    )
    assert data["keep_hashed"] is True
    assert data["mailer_backend"] == "django.core.mail.backends.smtp.EmailBackend"
    assert data["mailer_host"] == "localhost"
    assert data["mailer_use_tls"] is False
    assert data["secure_ssl_redirect"] is False
    assert data["session_cookie_secure"] is False
    assert data["csrf_cookie_secure"] is False
    assert data["hsts"] == 0
    assert data["proxy_header"] is None
    assert data["conn_max_age"] == 60
    assert data["conn_health_checks"] is True


def test_production_direct_https_enables_security_without_proxy_header() -> None:
    data = _inspect(_INSPECT_PROD, _production_env())

    assert data["debug"] is False
    assert data["deployment_env"] == "production"
    assert data["allowed_hosts"] == ["example.com"]
    assert data["secure_ssl_redirect"] is True
    assert data["session_cookie_secure"] is True
    assert data["csrf_cookie_secure"] is True
    assert data["hsts"] == 3600
    assert data["proxy_header"] is None


def test_production_https_behind_trusted_proxy_sets_only_the_proxy_header() -> None:
    env = _production_env()
    env["TRUST_X_FORWARDED_PROTO"] = "True"

    data = _inspect(_INSPECT_PROD, env)

    assert data["proxy_header"] == ["HTTP_X_FORWARDED_PROTO", "https"]
    assert data["secure_ssl_redirect"] is True
    assert data["session_cookie_secure"] is True
    assert data["csrf_cookie_secure"] is True


def test_database_url_works_without_postgres_password() -> None:
    env = _local_env()
    for key in (
        "POSTGRES_DB",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
        "POSTGRES_HOST",
        "POSTGRES_PORT",
    ):
        env.pop(key)
    env["DATABASE_URL"] = "postgres://user:password@db:5432/from-url"

    data = _inspect(_INSPECT_PROD, env)

    assert data["db_engine"] == "django.db.backends.postgresql"
    assert data["db_name"] == "from-url"


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"DEPLOYMENT_ENV": "staging"}, "DEPLOYMENT_ENV"),
        ({"HTTPS_ENABLED": "False"}, "HTTPS_ENABLED"),
        ({"SECURE_HSTS_SECONDS": "0"}, "SECURE_HSTS_SECONDS"),
        ({"ALLOWED_HOSTS": "*"}, "ALLOWED_HOSTS"),
        ({"ALLOWED_HOSTS": "localhost"}, "local hosts"),
        ({"ALLOWED_HOSTS": ""}, "ALLOWED_HOSTS"),
        ({"SECRET_KEY": "short"}, "SECRET_KEY"),
        ({"COMPANY_NAME": ""}, "COMPANY_NAME"),
        ({"SMTP_HOST": ""}, "SMTP_HOST"),
        ({"CSRF_TRUSTED_ORIGINS": "http://example.com"}, "https://"),
        ({"DATABASE_URL": "sqlite:///local.sqlite3"}, "PostgreSQL"),
    ],
)
def test_invalid_production_configuration_is_rejected(
    changes: dict[str, str], message: str
) -> None:
    env = _production_env()
    env.update(changes)

    result = _run(_INSPECT_PROD, env)

    assert result.returncode != 0
    assert message in result.stderr


def test_build_settings_need_only_static_collection_inputs() -> None:
    data = _inspect(
        _INSPECT_BUILD,
        {
            "STATIC_BUILD": "1",
            "SECRET_KEY": _TEST_SECRET,
            "POSTGRES_PASSWORD": "collectstatic-build-only",
        },
    )

    assert data["debug"] is False
    assert data["db_engine"] == "django.db.backends.dummy"
    assert data["static_storage"] == (
        "whitenoise.storage.CompressedManifestStaticFilesStorage"
    )
    assert data["keep_hashed"] is True


def test_build_settings_reject_application_startup() -> None:
    result = _run("import config.settings.build", {})

    assert result.returncode != 0
    assert "only available" in result.stderr


def test_wsgi_requires_an_explicit_settings_module() -> None:
    result = _run("import config.wsgi", {})

    assert result.returncode != 0
    assert "DJANGO_SETTINGS_MODULE" in result.stderr
