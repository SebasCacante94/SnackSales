"""Password validators for the project's NIST/OWASP-aligned policy.

Django ships the two checks that already cover most of the policy: a minimum
length and a blocklist of common passwords. The classes here keep those
checks but give them the Spanish sentences the product shows, and add the one
rule Django does not provide: an obvious repetition or sequence such as
``aaaaaaaaaaaaaaa``, ``123456789012345`` or ``qwertyuiopasdfg``.

The validators intentionally do not require uppercase letters, digits or
symbols. NIST SP 800-63B-4 asks for length and blocklist checks instead of
composition rules, and a long passphrase with spaces must remain valid.
"""

from __future__ import annotations

from itertools import pairwise

from django.contrib.auth.base_user import AbstractBaseUser
from django.contrib.auth.password_validation import (
    CommonPasswordValidator as DjangoCommonPasswordValidator,
)
from django.contrib.auth.password_validation import (
    MinimumLengthValidator as DjangoMinimumLengthValidator,
)
from django.contrib.auth.password_validation import (
    UserAttributeSimilarityValidator as DjangoUserAttributeSimilarityValidator,
)
from django.core.exceptions import ValidationError

from apps.accounts.password_policy import (
    MIN_PASSWORD_LENGTH,
    minimum_length_message,
)


class MinimumLengthValidator(DjangoMinimumLengthValidator):
    """Require the policy's minimum length with the product's sentence."""

    def __init__(self, min_length: int = MIN_PASSWORD_LENGTH) -> None:
        """Store the minimum, defaulting to the deployment's policy value."""
        super().__init__(min_length=min_length)

    def get_error_message(self) -> str:
        """Return the inline sentence for a too-short password."""
        return minimum_length_message(self.min_length)

    def get_help_text(self) -> str:
        """Return the help line used by the self-service password card."""
        return minimum_length_message(self.min_length)


class CommonPasswordValidator(DjangoCommonPasswordValidator):
    """Reject a password from Django's bundled common-password blocklist."""

    def get_error_message(self) -> str:
        """Return the inline sentence for a common password."""
        return "Esta contraseña es muy común o fácil de adivinar; elige otra."

    def get_help_text(self) -> str:
        """Return the help line used by the self-service password card."""
        return "Evita contraseñas comunes o fáciles de adivinar."


class UserAttributeSimilarityValidator(DjangoUserAttributeSimilarityValidator):
    """Reject a password built from the account's own identifiers.

    ``email`` is the login identifier in this project, so it replaces
    Django's default ``username`` attribute. First and last name are included
    because they are the other account values a user may reasonably try.
    """

    def __init__(
        self,
        user_attributes: tuple[str, ...] = ("email", "first_name", "last_name"),
        max_similarity: float = 0.7,
    ) -> None:
        """Restrict the comparison to the identifiers this User model has."""
        super().__init__(
            user_attributes=user_attributes,
            max_similarity=max_similarity,
        )

    def get_error_message(self) -> str:
        """Return the inline sentence for an account-derived password."""
        return (
            "No puedes utilizar tu correo electrónico o nombre de usuario "
            "como contraseña."
        )

    def get_help_text(self) -> str:
        """Return the help line used by the self-service password card."""
        return "No uses tu correo electrónico, nombre o apellido como contraseña."


class RepetitionValidator:
    """Reject visibly repetitive or sequential passwords.

    This is deliberately a small shape check, not a composition rule. It only
    examines passwords that already meet the minimum length, so a one-letter
    password is reported once by the length validator instead of twice. It
    covers the shapes a minimum length alone would let through:

    - a single character repeated (``aaaaaaaaaaaaaaa``);
    - a run of four or more equal characters inside a longer password;
    - a short unit repeated across the whole password (``abcabcabcabcabc``);
    - a cyclic numeric walk (``123456789012345``);
    - a monotonic alphabetic walk (``abcdefghijklmno``);
    - a long row from a standard keyboard layout (``qwertyuiopasdfg``),
      in either direction.
    """

    #: Standard Latin keyboard rows and one diagonal walk. Repeating each
    #: string lets a long fragment be recognised by a substring test.
    _KEYBOARD_SEQUENCES: tuple[str, ...] = (
        "1234567890",
        "qwertyuiopasdfghjklzxcvbnm",
        "azertyuiopqsdfghjklmwxcvbn",
        "qazwsxedcrfvtgbyhnujmikolp",
        "1qaz2wsx3edc4rfv5tgb6yhn7ujm8ik9ol0p",
    )

    def validate(
        self,
        password: str,
        user: AbstractBaseUser | None = None,
    ) -> None:
        """Reject a password whose whole shape is predictable."""
        del user
        if len(password) < MIN_PASSWORD_LENGTH:
            return

        normalized = password.casefold()
        if (
            self._is_single_character(normalized)
            or self._has_long_run(normalized)
            or self._is_repeated_pattern(normalized)
            or self._is_character_walk(normalized)
            or self._is_keyboard_walk(normalized)
        ):
            raise ValidationError(
                self.get_error_message(),
                code="password_too_predictable",
            )

    def get_error_message(self) -> str:
        """Return the inline sentence for a predictable password."""
        return "Esta contraseña es demasiado repetitiva o predecible; elige otra."

    def get_help_text(self) -> str:
        """Return the help line used by the self-service password card."""
        return "Evita secuencias o caracteres repetidos."

    @staticmethod
    def _is_single_character(value: str) -> bool:
        """Return whether every character in ``value`` is the same."""
        return len(set(value)) == 1

    @staticmethod
    def _has_long_run(value: str) -> bool:
        """Return whether four or more equal characters appear consecutively.

        A run this long is an obvious repetition even when the rest of the
        password is different. Three equal characters remain valid, which
        keeps ordinary passphrases usable.
        """
        return any(
            value[index] == value[index + 1] == value[index + 2] == value[index + 3]
            for index in range(len(value) - 3)
        )

    @staticmethod
    def _is_repeated_pattern(value: str) -> bool:
        """Return whether a short unit repeats across the whole password.

        The scan is quadratic in the password length. A multi-kilobyte input
        is already far beyond the policy floor, so skipping this heuristic
        there avoids turning a long field into a CPU sink without rejecting
        the password.
        """
        length = len(value)
        if length > 4096:
            return False
        for period in range(1, length // 2 + 1):
            repeated = (value[:period] * (length // period + 1))[:length]
            if value == repeated:
                return True
        return False

    @staticmethod
    def _is_character_walk(value: str) -> bool:
        """Return whether the whole password is one ascending/descending walk."""
        if value.isdecimal():
            digits = [int(character) for character in value]
            steps = [
                (next_digit - digit) % 10 for digit, next_digit in pairwise(digits)
            ]
            return bool(steps) and (
                all(step == 1 for step in steps) or all(step == 9 for step in steps)
            )

        if value.isascii() and value.isalpha():
            codes = [ord(character) for character in value]
            steps = [next_code - code for code, next_code in pairwise(codes)]
            return bool(steps) and (
                all(step == 1 for step in steps) or all(step == -1 for step in steps)
            )

        return False

    @classmethod
    def _is_keyboard_walk(cls, value: str) -> bool:
        """Return whether the password is a fragment of a keyboard row."""
        for sequence in cls._KEYBOARD_SEQUENCES:
            repeated = sequence * 4
            if value in repeated or value in repeated[::-1]:
                return True
        return False
