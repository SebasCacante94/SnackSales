"""Commercial company name normalization.

The visible company name is deployment configuration, not Sale data (ADR
0019). This module is deliberately a leaf: it imports no settings, models or
app-registry symbols, so ``config.settings.base`` can normalize
``COMPANY_NAME`` while the settings module is loading and before Django is
ready. The template-facing composition stays in ``apps.company.identity``.
"""

from __future__ import annotations

import unicodedata

from django.core.exceptions import ImproperlyConfigured

#: The commercial name used when the deployment does not configure one.
DEFAULT_COMPANY_NAME = "Snacksales"

#: The maximum accepted length of the normalized commercial name.
MAX_COMPANY_NAME_LENGTH = 60


def normalize_company_name(value: object) -> str:
    """Normalize and validate the configured commercial name.

    The name is visible in the shell, the public authentication pages, the
    reset email and every receipt, so an unusable value must fail the process
    at startup instead of rendering an empty header later. The value is
    trimmed, runs of whitespace are collapsed to one space, and empty values,
    line breaks, control characters and names longer than
    :data:`MAX_COMPANY_NAME_LENGTH` are rejected.

    Args:
        value: The raw value read from ``COMPANY_NAME``. Typed as ``object``
            because environment configuration is untrusted input; a
            non-string value is rejected with the same startup error.

    Returns:
        The commercial name ready to be rendered.

    Raises:
        ImproperlyConfigured: If the value is not a single printable line
            whose normalized length is between 1 and 60 characters. The
            message names the variable and never echoes the rejected value.
    """
    if not isinstance(value, str):
        raise ImproperlyConfigured(
            "COMPANY_NAME must be a single-line text value of at most 60 characters."
        )

    for character in value:
        category = unicodedata.category(character)
        if category.startswith("C") or category in {"Zl", "Zp"}:
            raise ImproperlyConfigured(
                "COMPANY_NAME must not contain line breaks or control characters."
            )

    name = " ".join(value.split())
    if not name:
        raise ImproperlyConfigured("COMPANY_NAME must not be empty.")
    if len(name) > MAX_COMPANY_NAME_LENGTH:
        raise ImproperlyConfigured(
            "COMPANY_NAME must not exceed 60 characters after normalization."
        )
    return name


def company_initial(name: str) -> str:
    """Return the display initial for a commercial name.

    The preference order is the first alphanumeric character, then the first
    non-space character, then ``?`` as a last-resort marker. The result is
    upper-cased and always one character: a case mapping that expands (for
    example ``ß`` -> ``SS``) contributes its first letter, so the fallback
    circle never overflows.
    """
    for character in name:
        if character.isalnum():
            return character.upper()[0]
    for character in name:
        if not character.isspace():
            return character.upper()[0]
    return "?"
