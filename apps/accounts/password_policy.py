"""Password policy constants shared by settings and the reset screen.

The policy follows NIST SP 800-63B-4 and OWASP for a deployment without
mandatory MFA: a 15-character minimum, a common-password blocklist, an
account-attribute similarity check and a small predictable-pattern check.
It deliberately does not require character composition or periodic
expiration, and it does not forbid numeric-only passwords when they are long
and unpredictable.

This module is a leaf. ``config.settings.base`` imports it before the app
registry is ready, so it must not import Django models, settings or forms.
The validator classes themselves live in ``password_validation`` so the
settings module can reference them by import path.
"""

from __future__ import annotations

from typing import Any

#: NIST SP 800-63B-4 requires 15 characters for single-factor
#: authentication. The product has no mandatory MFA, so 15 is the floor.
MIN_PASSWORD_LENGTH = 15


def minimum_length_message(min_length: int = MIN_PASSWORD_LENGTH) -> str:
    """Return the user-facing sentence for a too-short password."""
    return f"La contraseña debe tener al menos {min_length} caracteres."


#: The one-line guidance shown under the reset screen's new-password field.
#: It is intentionally shorter than Django's generated validator list: the
#: reset card is a focused, single-purpose screen, and the detailed error
#: sentence still appears inline when a rule fails.
PASSWORD_HELP_TEXT = (
    f"Usa al menos {MIN_PASSWORD_LENGTH} caracteres. "
    "Evita contraseñas comunes o datos de tu cuenta."
)

#: The effective policy, in the order Django reports its help texts. Length is
#: first so a short password reports its primary correction before the other
#: checks, and the profile's "Reglas a considerar" list follows the same order.
#: Numeric passwords are intentionally absent: NIST rejects a blanket numeric
#: ban, and the repetition validator still rejects obvious numeric sequences.
_VALIDATION_MODULE = "apps.accounts.password_validation"
PASSWORD_VALIDATORS: list[dict[str, Any]] = [
    {
        "NAME": f"{_VALIDATION_MODULE}.MinimumLengthValidator",
        "OPTIONS": {"min_length": MIN_PASSWORD_LENGTH},
    },
    {"NAME": f"{_VALIDATION_MODULE}.UserAttributeSimilarityValidator"},
    {"NAME": f"{_VALIDATION_MODULE}.CommonPasswordValidator"},
    {"NAME": f"{_VALIDATION_MODULE}.RepetitionValidator"},
]
