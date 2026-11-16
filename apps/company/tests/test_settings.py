"""Startup wiring tests for the ``COMPANY_NAME`` contract.

The unit tests pin the pure normalizer; these tests prove
``config/settings/base.py`` actually applies it while the settings module is
loading. A fresh interpreter is the only honest way to observe the startup
path without mutating the live ``settings`` object for the rest of the suite.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from django.conf import settings

pytestmark = pytest.mark.unit

REPO_ROOT = Path(settings.BASE_DIR)


def _run_settings_import(company_name: str) -> subprocess.CompletedProcess[str]:
    """Import the base settings in a fresh interpreter with ``COMPANY_NAME``."""
    env = os.environ.copy()
    env["COMPANY_NAME"] = company_name
    return subprocess.run(
        [
            sys.executable,
            "-c",
            "import config.settings.base as s; print(s.COMPANY_NAME)",
        ],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )


class TestSettingsCompanyName:
    """The startup contract is wired, not only implemented in a helper."""

    def test_when_configured_with_spaces_should_expose_the_normalized_value(
        self,
    ) -> None:
        result = _run_settings_import("  Snack   Sales  ")

        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "Snack Sales"

    def test_when_configured_with_a_line_break_should_fail_the_process(self) -> None:
        result = _run_settings_import("Snack\nSales")

        assert result.returncode != 0
        assert "COMPANY_NAME" in result.stderr
