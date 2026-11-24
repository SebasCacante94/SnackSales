"""Unit tests for the NIST/OWASP password policy (BUG-114 / SEC-001).

The policy has four independent rules: account-attribute similarity, a
15-character minimum, Django's common-password blocklist and the project's
predictable-pattern check. These tests pin each rule's acceptance and
rejection matrix, the exact Spanish sentences, and the settings wiring that
makes the policy effective for every form that calls Django's validator.
"""

from __future__ import annotations

from typing import Any

import pytest
from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from apps.accounts.models import User
from apps.accounts.password_policy import (
    MIN_PASSWORD_LENGTH,
    PASSWORD_HELP_TEXT,
    PASSWORD_VALIDATORS,
    minimum_length_message,
)
from apps.accounts.password_validation import (
    CommonPasswordValidator,
    MinimumLengthValidator,
    RepetitionValidator,
    UserAttributeSimilarityValidator,
)

pytestmark = pytest.mark.unit


def _messages(validator: Any, password: str, user: User | None = None) -> list[str]:
    """Return the messages a validator raises for ``password``."""
    with pytest.raises(ValidationError) as exc_info:
        validator.validate(password, user)
    return [str(message) for message in exc_info.value.messages]


class TestMinimumLengthValidator:
    """The floor is 15 because this deployment has no mandatory MFA."""

    def test_should_reject_fourteen_characters(self) -> None:
        validator = MinimumLengthValidator()

        messages = _messages(validator, "a" * 14)

        assert messages == ["La contraseña debe tener al menos 15 caracteres."]

    def test_should_accept_fifteen_characters(self) -> None:
        MinimumLengthValidator().validate("a" * 15)

    def test_should_count_unicode_code_points(self) -> None:
        """Python's len() and the browser's Array.from agree on code points."""
        validator = MinimumLengthValidator()

        with pytest.raises(ValidationError):
            validator.validate("🙂" * 14)

        validator.validate("🙂" * 15)

    def test_should_accept_passwords_longer_than_sixty_four_characters(self) -> None:
        MinimumLengthValidator().validate("x" * 256)

    def test_should_expose_the_same_sentence_as_help_text(self) -> None:
        assert MinimumLengthValidator().get_help_text() == (
            "La contraseña debe tener al menos 15 caracteres."
        )


class TestCommonPasswordValidator:
    """Django's 20k blocklist covers the obvious dictionary and keyboard hits."""

    @pytest.mark.parametrize("password", ["password", "qwerty", "admin", "123456"])
    def test_should_reject_a_common_password(self, password: str) -> None:
        messages = _messages(CommonPasswordValidator(), password)

        assert messages == [
            "Esta contraseña es muy común o fácil de adivinar; elige otra."
        ]

    def test_should_reject_a_common_password_at_the_minimum_length(self) -> None:
        """The blocklist is not limited to short passwords."""

        messages = _messages(CommonPasswordValidator(), "12345678900987654321")

        assert messages == [
            "Esta contraseña es muy común o fácil de adivinar; elige otra."
        ]

    def test_should_accept_a_non_dictionary_passphrase(self) -> None:
        CommonPasswordValidator().validate("murcielago verde")


class TestUserAttributeSimilarityValidator:
    """The account's own email, first name and last name are not secrets."""

    def test_should_reject_the_email_as_the_password(self) -> None:
        user = User(
            email="vendor@example.com",
            first_name="Carlos",
            last_name="Pérez",
        )

        messages = _messages(
            UserAttributeSimilarityValidator(),
            "vendor@example.com",
            user,
        )

        assert messages == [
            "No puedes utilizar tu correo electrónico o nombre de usuario "
            "como contraseña."
        ]

    def test_should_reject_a_name_variant(self) -> None:
        user = User(
            email="vendor@example.com",
            first_name="Carlos",
            last_name="Pérez",
        )

        with pytest.raises(ValidationError):
            UserAttributeSimilarityValidator().validate("Carlos", user)

    def test_should_accept_an_unrelated_passphrase(self) -> None:
        user = User(
            email="vendor@example.com",
            first_name="Carlos",
            last_name="Pérez",
        )

        UserAttributeSimilarityValidator().validate(
            "murcielago verde",
            user,
        )


class TestRepetitionValidator:
    """Only visibly predictable shapes are rejected, never a numeric ban."""

    @pytest.mark.parametrize(
        "password",
        [
            "aaaaaaaaaaaaaaa",
            "ana" + "a" * 30,
            "123456789012345",
            "987654321098765",
            "abcdefghijklmno",
            "qwertyuiopasdfg",
            "mnbvcxzlkjhgfdsa",
            "abcabcabcabcabc",
        ],
    )
    def test_should_reject_a_predictable_shape(self, password: str) -> None:
        messages = _messages(RepetitionValidator(), password)

        assert messages == [
            "Esta contraseña es demasiado repetitiva o predecible; elige otra."
        ]

    @pytest.mark.parametrize(
        "password",
        [
            "739205184637291",
            "murcielago verde",
            "una frase larga con espacios",
            "contraseña con acentos 2026",
            "anaaabbbccc2026",
        ],
    )
    def test_should_accept_an_unpredictable_password(self, password: str) -> None:
        RepetitionValidator().validate(password)

    def test_should_reject_a_reversed_keyboard_walk(self) -> None:
        """BUG-115 / UIX-123: the reversed row is a walk too."""
        messages = _messages(RepetitionValidator(), "mnbvcxzlkjhgfdsa")

        assert messages == [
            "Esta contraseña es demasiado repetitiva o predecible; elige otra."
        ]

    def test_should_reject_four_equal_characters_in_a_longer_password(self) -> None:
        """Runs of four are the boundary; three remain acceptable."""
        messages = _messages(RepetitionValidator(), "anaaaa" + "bcdefghijklmnop")

        assert messages == [
            "Esta contraseña es demasiado repetitiva o predecible; elige otra."
        ]

    def test_should_leave_a_short_password_to_the_length_rule(self) -> None:
        """A one-letter password is reported once, not by two validators."""
        RepetitionValidator().validate("a")

    def test_should_not_treat_non_decimal_unicode_digits_as_integers(self) -> None:
        """A printable Unicode password must not raise a ValueError."""
        RepetitionValidator().validate("²a³b¹c⁰d⁴e⁵f⁶g")


class TestConfiguredPolicy:
    """The settings wiring is the contract every form inherits."""

    def test_should_use_fifteen_characters(self) -> None:
        assert MIN_PASSWORD_LENGTH == 15
        assert minimum_length_message() == (
            "La contraseña debe tener al menos 15 caracteres."
        )
        assert PASSWORD_HELP_TEXT == (
            "Usa al menos 15 caracteres. Evita contraseñas comunes o datos "
            "de tu cuenta."
        )

    def test_should_not_ban_numeric_passwords_by_composition(self) -> None:
        names = [entry["NAME"] for entry in PASSWORD_VALIDATORS]

        assert not any("NumericPasswordValidator" in name for name in names)

    def test_should_order_length_before_other_rules(self) -> None:
        """UIX-126: a short password reports its primary correction first."""
        names = [entry["NAME"] for entry in PASSWORD_VALIDATORS]

        assert names[0].endswith("MinimumLengthValidator")

    def test_should_configure_the_minimum_length_option(self) -> None:
        minimum = next(
            entry
            for entry in PASSWORD_VALIDATORS
            if entry["NAME"].endswith("MinimumLengthValidator")
        )

        assert minimum["OPTIONS"] == {"min_length": 15}

    def test_should_be_the_effective_runtime_policy(self) -> None:
        assert settings.AUTH_PASSWORD_VALIDATORS == PASSWORD_VALIDATORS

    def test_should_reject_a_short_password_through_django(self) -> None:
        with pytest.raises(ValidationError):
            validate_password("a")

    def test_should_reject_a_repetitive_password_through_django(self) -> None:
        with pytest.raises(ValidationError):
            validate_password("aaaaaaaaaaaaaaa")

    def test_should_reject_a_numeric_sequence_through_django(self) -> None:
        with pytest.raises(ValidationError):
            validate_password("123456789012345")

    def test_should_accept_an_unpredictable_numeric_password(self) -> None:
        validate_password("739205184637291")

    def test_should_accept_a_long_passphrase_with_spaces(self) -> None:
        validate_password("una frase larga con espacios y acentos: ñandú 2026")
