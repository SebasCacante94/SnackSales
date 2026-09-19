"""Validators and normalizers for Client contact fields.

The NIT and phone are optional on a Client but, when provided, must be
valid (BR-017 / FR-031 / FR-032). Both algorithms live here in a single
implementation reused by the create/update services (authoritative
enforcement) and by the presentation forms (inline feedback). Normalization
stores the NIT as a bare digit string and the phone in E.164; the message
text is imported from ``apps.customers.exceptions`` so there is exactly one
canonical wording across services, forms, and views.
"""

from __future__ import annotations

import re

import phonenumbers
from django.core.exceptions import ValidationError

from apps.customers.exceptions import NIT_INVALID_MESSAGE, PHONE_INVALID_MESSAGE

# The official weight table for the Colombian NIT verification digit,
# applied right-to-left (15 positions).
NIT_DV_WEIGHTS = (3, 7, 13, 17, 19, 23, 29, 37, 41, 43, 47, 53, 59, 67, 71)

NIT_SEPARATOR_PATTERN = re.compile(r"[ .\-]")
NIT_DIGITS_PATTERN = re.compile(r"[0-9]+")

PHONE_DEFAULT_REGION = "CO"


def normalize_nit(value: str) -> str:
    """Normalize a NIT string to its digit-only canonical form.

    The declaration may carry conventional separators (spaces, dots,
    dashes), e.g. ``900.123.456-8``; they are stripped so the stored value
    is always the bare digits ``9001234568`` (BR-017). A blank input stays
    blank because the NIT is optional.

    Args:
        value: The raw NIT string.

    Returns:
        The NIT reduced to ASCII digits, or ``""`` when blank.

    Raises:
        ValidationError: If, after stripping separators, the value still
            contains any non-digit character.
    """
    normalized = NIT_SEPARATOR_PATTERN.sub("", value)
    if normalized and not NIT_DIGITS_PATTERN.fullmatch(normalized):
        raise ValidationError(NIT_INVALID_MESSAGE)
    return normalized


def _nit_dv(base: str) -> int:
    """Compute the official Colombian NIT verification digit for ``base``.

    Weights apply right-to-left over the 15-position official table; the
    modulo-11 remainder is the DV when it is 0 or 1, otherwise the DV is
    ``11 - remainder``. Bases longer than the table cannot be covered by the
    weights and are rejected by ``validate_nit`` before this is reached.
    """
    total = sum(
        int(digit) * weight
        for digit, weight in zip(reversed(base), NIT_DV_WEIGHTS, strict=False)
    )
    remainder = total % 11
    return remainder if remainder < 2 else 11 - remainder


def validate_nit(value: str) -> None:
    """Validate a NIT's verification digit (BR-017).

    The declared digit (the last one after separators are stripped) must
    match the official Colombian modulo-11 algorithm applied to the
    remaining base digits. A blank value is accepted because the field is
    optional; a base longer than the 15-position weight table is rejected
    because the algorithm cannot cover it (a structural limit of the
    algorithm, not a legal maximum).

    Args:
        value: The raw NIT string, separators allowed.

    Raises:
        ValidationError: If the NIT is not structurally valid or its
            verification digit does not match.
    """
    normalized = normalize_nit(value)
    if not normalized:
        return
    base, declared_digit = normalized[:-1], normalized[-1]
    if not base or len(base) > len(NIT_DV_WEIGHTS):
        raise ValidationError(NIT_INVALID_MESSAGE)
    if int(declared_digit) != _nit_dv(base):
        raise ValidationError(NIT_INVALID_MESSAGE)


def _parse_colombian_phone(value: str) -> phonenumbers.PhoneNumber:
    """Parse ``value`` and require a valid number that belongs to Colombia.

    Parsing uses ``CO`` as the default region, so a bare national number
    like ``3001234567`` and an international ``+57 ...`` both resolve; a
    valid number that belongs to any other country is rejected because the
    business requires a Colombian phone (BR-017).

    Args:
        value: The phone string; must not be blank.

    Returns:
        The parsed PhoneNumber.

    Raises:
        ValidationError: If the number cannot be parsed, is not valid, or
            belongs to a country other than Colombia.
    """
    try:
        parsed = phonenumbers.parse(value, PHONE_DEFAULT_REGION)
    except phonenumbers.NumberParseException as exc:
        raise ValidationError(PHONE_INVALID_MESSAGE) from exc
    if not phonenumbers.is_valid_number(parsed):
        raise ValidationError(PHONE_INVALID_MESSAGE)
    if phonenumbers.region_code_for_number(parsed) != PHONE_DEFAULT_REGION:
        raise ValidationError(PHONE_INVALID_MESSAGE)
    return parsed


def validate_phone(value: str) -> None:
    """Validate a phone number as a valid Colombian number (BR-017).

    A blank value is accepted because the field is optional.

    Args:
        value: The raw phone string.

    Raises:
        ValidationError: If the number is not a valid Colombian number.
    """
    if not value.strip():
        return
    _parse_colombian_phone(value)


def normalize_phone(value: str) -> str:
    """Normalize a Colombian phone number to its E.164 canonical form.

    ``300 123 4567``, ``300-123-4567``, ``3001234567`` and ``+57 300 123
    4567`` all store as ``+573001234567`` so the persisted value is unique
    regardless of how the Administrator typed it (BR-017 / FR-032).

    Args:
        value: The raw phone string; blank is accepted.

    Returns:
        The E.164 form, or ``""`` when blank.

    Raises:
        ValidationError: If the number is not a valid Colombian number.
    """
    if not value.strip():
        return ""
    parsed = _parse_colombian_phone(value)
    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)
