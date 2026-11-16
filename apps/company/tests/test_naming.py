"""Unit tests for the commercial name contract.

``COMPANY_NAME`` is deployment configuration (ADR 0019), so these tests pin
the normalization, the startup validation and the initial fallback that the
settings module relies on. They stay free of database and rendered templates;
the visible surfaces are covered by ``test_surfaces.py``.
"""

from __future__ import annotations

import pytest
from django.core.exceptions import ImproperlyConfigured

from apps.company.naming import (
    DEFAULT_COMPANY_NAME,
    MAX_COMPANY_NAME_LENGTH,
    company_initial,
    normalize_company_name,
)

pytestmark = pytest.mark.unit


class TestNormalizeCompanyName:
    """``COMPANY_NAME`` accepts a normal commercial name and nothing else."""

    def test_when_not_configured_should_use_the_approved_default(self) -> None:
        assert DEFAULT_COMPANY_NAME == "Snacksales"
        assert normalize_company_name(DEFAULT_COMPANY_NAME) == "Snacksales"

    def test_when_configured_should_accept_the_business_name(self) -> None:
        assert normalize_company_name("Snacho's") == "Snacho's"

    def test_when_surrounded_by_spaces_should_trim_them(self) -> None:
        assert normalize_company_name("  Snacksales  ") == "Snacksales"

    def test_when_has_internal_runs_should_collapse_them_to_one_space(self) -> None:
        assert normalize_company_name("Snack   Sales") == "Snack Sales"

    def test_when_has_accents_and_apostrophes_should_preserve_them(self) -> None:
        assert normalize_company_name("  Snacho's  Ñandú  ") == "Snacho's Ñandú"

    @pytest.mark.parametrize("raw", ["", "   ", "\n", "\t", "\x00"])
    def test_when_empty_or_only_whitespace_or_control_should_reject(
        self, raw: str
    ) -> None:
        with pytest.raises(ImproperlyConfigured, match="COMPANY_NAME"):
            normalize_company_name(raw)

    @pytest.mark.parametrize(
        "raw",
        [
            "Snack\nSales",
            "Snack\rSales",
            "Snack\x00Sales",
            "Snack\u2028Sales",
            "Snack\u2029Sales",
            "Snack\u200bSales",
        ],
    )
    def test_when_contains_a_line_break_or_control_should_reject(
        self, raw: str
    ) -> None:
        with pytest.raises(ImproperlyConfigured, match="COMPANY_NAME"):
            normalize_company_name(raw)

    @pytest.mark.parametrize("raw", [None, 123, b"Snacksales"])
    def test_when_not_a_string_should_reject(self, raw: object) -> None:
        with pytest.raises(ImproperlyConfigured, match="COMPANY_NAME"):
            normalize_company_name(raw)

    def test_when_too_long_should_reject_without_echoing_the_value(self) -> None:
        raw = "x" * (MAX_COMPANY_NAME_LENGTH + 1)

        with pytest.raises(ImproperlyConfigured) as error:
            normalize_company_name(raw)

        assert "COMPANY_NAME" in str(error.value)
        assert raw not in str(error.value)

    def test_when_exactly_the_maximum_should_accept(self) -> None:
        raw = "x" * MAX_COMPANY_NAME_LENGTH

        assert normalize_company_name(raw) == raw


class TestCompanyInitial:
    """The fallback initial is deterministic and never empty."""

    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("Snacksales", "S"),
            ("snacksales", "S"),
            ("  Snacho's", "S"),
            ("¡Hola!", "H"),
            ("Éxito", "É"),
            ("!!!", "!"),
            ("ßeta", "S"),
        ],
    )
    def test_when_name_has_characters_should_use_the_first_preference(
        self, name: str, expected: str
    ) -> None:
        assert company_initial(name) == expected

    def test_when_name_has_only_spaces_should_return_the_marker(self) -> None:
        assert company_initial("   ") == "?"
