"""Unit tests for the Client NIT and phone validators (BR-017).

The NIT and phone are optional Client fields; when provided, the NIT must
carry a valid Colombian verification digit and the phone must be a valid
Colombian number. These tests pin the algorithm (including the remainder-0
and remainder-1 branches) and the E.164/separator normalization, without a
database.
"""

import pytest
from django.core.exceptions import ValidationError

from apps.customers.exceptions import NIT_INVALID_MESSAGE, PHONE_INVALID_MESSAGE
from apps.customers.validators import (
    normalize_nit,
    normalize_phone,
    validate_nit,
    validate_phone,
)


@pytest.mark.unit
class TestNormalizeNit:
    """normalize_nit strips separators and reduces the value to digits."""

    def test_plain_digits_unchanged(self) -> None:
        assert normalize_nit("9001234568") == "9001234568"

    def test_dots_dashes_spaces_stripped(self) -> None:
        assert normalize_nit("900.123.456-8") == "9001234568"
        assert normalize_nit("900 123 456-8") == "9001234568"

    def test_blank_stays_blank(self) -> None:
        assert normalize_nit("") == ""
        assert normalize_nit("   ") == ""

    def test_non_digit_rejected(self) -> None:
        with pytest.raises(ValidationError) as excinfo:
            normalize_nit("9001234568A")
        assert excinfo.value.messages == [NIT_INVALID_MESSAGE]


@pytest.mark.unit
class TestValidateNit:
    """validate_nit enforces the official Colombian verification digit."""

    def test_valid_verification_digit_accepted(self) -> None:
        validate_nit("900123456-8")
        validate_nit("9001234568")

    def test_separators_accepted(self) -> None:
        validate_nit("900.123.456-8")

    def test_remainder_zero_dv_accepted(self) -> None:
        validate_nit("8309999990")

    def test_remainder_one_dv_accepted(self) -> None:
        validate_nit("900000031")

    def test_wrong_verification_digit_rejected(self) -> None:
        with pytest.raises(ValidationError):
            validate_nit("900123456-7")
        with pytest.raises(ValidationError):
            validate_nit("9001234567")

    def test_blank_accepted(self) -> None:
        validate_nit("")
        validate_nit("   ")

    def test_non_digit_rejected(self) -> None:
        with pytest.raises(ValidationError):
            validate_nit("9A0123456-8")

    def test_base_longer_than_weight_table_rejected(self) -> None:
        with pytest.raises(ValidationError):
            validate_nit("12345678901234565")

    def test_bare_zero_rejected(self) -> None:
        with pytest.raises(ValidationError):
            validate_nit("0")


@pytest.mark.unit
class TestValidatePhone:
    """validate_phone requires a valid number that belongs to Colombia."""

    def test_colombian_mobile_accepted(self) -> None:
        validate_phone("3001234567")
        validate_phone("+57 300 123 4567")
        validate_phone("300-123-4567")

    def test_colombian_landline_accepted(self) -> None:
        validate_phone("6011234567")

    def test_blank_accepted(self) -> None:
        validate_phone("")
        validate_phone("  ")

    def test_malformed_rejected(self) -> None:
        for value in ("123", "300123456", "30012345678", "ABCD"):
            with pytest.raises(ValidationError):
                validate_phone(value)

    def test_foreign_number_rejected(self) -> None:
        with pytest.raises(ValidationError):
            validate_phone("+34 600 123 456")


@pytest.mark.unit
class TestNormalizePhone:
    """normalize_phone persists the value in E.164 canonical form."""

    def test_e164_canonical_form(self) -> None:
        assert normalize_phone("3001234567") == "+573001234567"
        assert normalize_phone("300-123-4567") == "+573001234567"
        assert normalize_phone("+57 300 123 4567") == "+573001234567"
        assert normalize_phone("+573001234567") == "+573001234567"

    def test_landline_e164(self) -> None:
        assert normalize_phone("6011234567") == "+576011234567"

    def test_blank_normalizes_to_empty(self) -> None:
        assert normalize_phone("") == ""
        assert normalize_phone("   ") == ""

    def test_invalid_raises_with_canonical_message(self) -> None:
        with pytest.raises(ValidationError) as excinfo:
            normalize_phone("123")
        assert excinfo.value.messages == [PHONE_INVALID_MESSAGE]
