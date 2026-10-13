"""HTTP tests for the password card of "Mi perfil" (My Profile ticket 06).

The password card shares the one ``accounts:my_profile`` URL with the identity
card behind a hidden ``form`` discriminator. These tests exercise the external
behavior only - HTTP status, database state, audit rows and session state - over
the same HTTP seam as the identity tests: a valid change rotates the password,
keeps the current session, invalidates the others and audits atomically without
recording any secret; an invalid change re-renders with inline errors and never
echoes a password; a missing or unknown discriminator is a 400.

The password path is checked both with the test environment's password
validators disabled (the default here) and with a validator enabled through
``override_settings``, because the help text and the validator failures come
from the environment's effective configuration, never from rules hardcoded in
the screen.
"""

from typing import Any, cast

import pytest
from django.test import override_settings
from django.urls import reverse

from apps.accounts import views
from apps.accounts.models import User
from apps.accounts.tests.factories import VendorFactory
from apps.audit.models import AuditLog
from tests.sessions import DEFAULT_PASSWORD, screen_markup, signed_in_as

pytestmark = pytest.mark.django_db

SUCCESS_MESSAGE = "Contraseña actualizada correctamente."
INFO_MESSAGE = "Por seguridad, se cerraron tus otras sesiones activas."
NEW_PASSWORD = "NuevaClaveSegura2026"
WRONG_OLD_PASSWORD = "ClaveViejaEquivocada"
MIN_LENGTH_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"}
]


def _url() -> str:
    return reverse("accounts:my_profile")


def _password_data(
    *,
    old: str = DEFAULT_PASSWORD,
    new1: str = NEW_PASSWORD,
    new2: str = NEW_PASSWORD,
    discriminator: str | None = "password",
) -> dict[str, str]:
    """Build a password-card payload, with or without the discriminator."""
    data = {"old_password": old, "new_password1": new1, "new_password2": new2}
    if discriminator is not None:
        data["form"] = discriminator
    return data


def _password_audit_rows(user: User) -> list[AuditLog]:
    return list(
        AuditLog.objects.filter(
            action=AuditLog.Action.USER_UPDATED,
            entity_type="accounts.user",
            entity_id=user.pk,
            field="password",
        )
    )


class TestProfilePasswordGet:
    """Both cards render unbound, with the three password inputs and their hints."""

    def test_get_should_render_the_three_password_fields(self) -> None:
        user = cast(User, VendorFactory())

        markup = screen_markup(signed_in_as(user).get(_url()))

        assert 'name="old_password"' in markup
        assert 'name="new_password1"' in markup
        assert 'name="new_password2"' in markup

    def test_get_should_ship_the_correct_autocomplete_attributes(self) -> None:
        user = cast(User, VendorFactory())

        markup = screen_markup(signed_in_as(user).get(_url()))

        assert 'autocomplete="current-password"' in markup
        assert markup.count('autocomplete="new-password"') == 2

    def test_get_should_leave_both_forms_unbound(self) -> None:
        user = cast(User, VendorFactory())

        response = signed_in_as(user).get(_url())

        assert response.context["form"].is_bound is False
        assert response.context["password_form"].is_bound is False


class TestProfilePasswordChangeSuccess:
    """A valid change rotates the password, PRGs and keeps the current session."""

    def test_post_when_valid_should_change_password_and_prg_with_messages(self) -> None:
        user = cast(User, VendorFactory())
        http = signed_in_as(user)

        response = http.post(_url(), data=_password_data())
        user.refresh_from_db()

        assert response.status_code == 302
        assert response["Location"] == _url()
        assert user.check_password(NEW_PASSWORD)
        page = http.get(_url()).content
        assert SUCCESS_MESSAGE.encode() in page
        assert INFO_MESSAGE.encode() in page

    def test_post_when_valid_should_keep_the_current_session(self) -> None:
        user = cast(User, VendorFactory())
        http = signed_in_as(user)

        http.post(_url(), data=_password_data())

        assert http.get(_url()).status_code == 200

    def test_post_when_valid_should_invalidate_other_sessions(self) -> None:
        user = cast(User, VendorFactory())
        current = signed_in_as(user)
        other = signed_in_as(user)

        current.post(_url(), data=_password_data())

        other_response = other.get(_url())
        assert other_response.status_code == 302
        assert reverse("accounts:login") in other_response["Location"]

    def test_post_when_valid_should_audit_password_without_values(self) -> None:
        user = cast(User, VendorFactory())

        signed_in_as(user).post(_url(), data=_password_data())

        rows = _password_audit_rows(user)
        assert len(rows) == 1
        assert rows[0].user_id == user.pk
        assert rows[0].old_value is None
        assert rows[0].new_value is None

    def test_post_when_valid_should_not_leak_the_password_in_html(self) -> None:
        user = cast(User, VendorFactory())
        http = signed_in_as(user)

        http.post(_url(), data=_password_data())
        page = http.get(_url()).content.decode()

        assert NEW_PASSWORD not in page
        assert DEFAULT_PASSWORD not in page


class TestProfilePasswordChangeErrors:
    """Invalid submissions re-render with inline errors and write nothing."""

    def test_post_when_old_password_wrong_should_render_inline_error(self) -> None:
        user = cast(User, VendorFactory())
        http = signed_in_as(user)

        response = http.post(_url(), data=_password_data(old=WRONG_OLD_PASSWORD))
        user.refresh_from_db()

        assert response.status_code == 200
        assert "antigua es incorrecta" in screen_markup(response)
        assert user.check_password(DEFAULT_PASSWORD)
        assert not _password_audit_rows(user)

    def test_post_when_confirmation_mismatch_should_render_inline_error(self) -> None:
        user = cast(User, VendorFactory())

        response = signed_in_as(user).post(
            _url(), data=_password_data(new2="OtraClaveDistinta2026")
        )

        assert response.status_code == 200
        assert "no coinciden" in screen_markup(response)

    def test_post_when_invalid_should_not_echo_the_password(self) -> None:
        user = cast(User, VendorFactory())

        response = signed_in_as(user).post(
            _url(), data=_password_data(old=WRONG_OLD_PASSWORD)
        )
        markup = screen_markup(response)

        assert NEW_PASSWORD not in markup
        assert WRONG_OLD_PASSWORD not in markup

    def test_post_when_invalid_should_bind_only_the_password_form(self) -> None:
        user = cast(User, VendorFactory())

        response = signed_in_as(user).post(
            _url(), data=_password_data(old=WRONG_OLD_PASSWORD)
        )

        assert response.context["password_form"].is_bound is True
        assert response.context["form"].is_bound is False


class TestProfilePasswordValidatorsEnabled:
    """With a validator active, its rules and help text surface on the screen.

    ``override_settings`` is applied per method (a plain pytest class is not a
    ``SimpleTestCase``), and it emits ``setting_changed`` so the validator
    registry's cache is cleared and the enabled validator is actually in force.
    """

    @override_settings(AUTH_PASSWORD_VALIDATORS=MIN_LENGTH_VALIDATORS)
    def test_get_should_render_the_new_password_help_text(self) -> None:
        user = cast(User, VendorFactory())

        markup = screen_markup(signed_in_as(user).get(_url()))

        assert "8 caracteres" in markup

    @override_settings(AUTH_PASSWORD_VALIDATORS=MIN_LENGTH_VALIDATORS)
    def test_post_when_new_password_too_short_should_render_validator_error(
        self,
    ) -> None:
        user = cast(User, VendorFactory())

        response = signed_in_as(user).post(
            _url(), data=_password_data(new1="corta", new2="corta")
        )
        user.refresh_from_db()

        assert response.status_code == 200
        assert "demasiado corta" in screen_markup(response)
        assert user.check_password(DEFAULT_PASSWORD)

    @override_settings(AUTH_PASSWORD_VALIDATORS=MIN_LENGTH_VALIDATORS)
    def test_post_when_new_password_meets_validator_should_change(self) -> None:
        user = cast(User, VendorFactory())

        response = signed_in_as(user).post(_url(), data=_password_data())
        user.refresh_from_db()

        assert response.status_code == 302
        assert user.check_password(NEW_PASSWORD)


class TestProfilePasswordDiscriminator:
    """A missing or unknown discriminator is a 400 that writes nothing."""

    def test_post_when_discriminator_missing_should_return_400(self) -> None:
        user = cast(User, VendorFactory())
        http = signed_in_as(user)

        response = http.post(_url(), data=_password_data(discriminator=None))
        user.refresh_from_db()

        assert response.status_code == 400
        assert user.check_password(DEFAULT_PASSWORD)
        assert not _password_audit_rows(user)

    def test_post_when_discriminator_unknown_should_return_400(self) -> None:
        user = cast(User, VendorFactory())

        response = signed_in_as(user).post(
            _url(), data=_password_data(discriminator="otro")
        )

        assert response.status_code == 400


def _raise_audit_failure(**_: Any) -> None:
    """Stand-in for ``log_action`` that always fails."""
    raise RuntimeError("audit write failed")


class TestProfilePasswordAtomicity:
    """The password save and its audit row commit or roll back together."""

    def test_post_when_audit_write_fails_should_roll_back_password(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        user = cast(User, VendorFactory())
        http = signed_in_as(user)
        monkeypatch.setattr(views, "log_action", _raise_audit_failure)

        with pytest.raises(RuntimeError, match="audit write failed"):
            http.post(_url(), data=_password_data())

        user.refresh_from_db()
        assert user.check_password(DEFAULT_PASSWORD)
        assert not user.check_password(NEW_PASSWORD)
        assert not _password_audit_rows(user)
