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

from __future__ import annotations

import re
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


def _draft_script(markup: str) -> str:
    """Return only the UIX-126 password-draft script block."""
    marker = "window.SnacksalesProfilePasswordDraft"
    index = markup.index(marker)
    start = markup.rfind("<script>", 0, index)
    end = markup.index("</script>", index)
    return markup[start:end]


def _visibility_script(markup: str) -> str:
    """Return only the UIX-128 password-visibility script block."""
    marker = "window.SnacksalesProfilePasswordVisibility"
    index = markup.index(marker)
    start = markup.rfind("<script>", 0, index)
    end = markup.index("</script>", index)
    return markup[start:end]


def _label_for(markup: str, field_id: str) -> str:
    """Return the whole ``<label>`` that names ``field_id``."""
    match = re.search(
        rf'<label\b[^>]*\bfor="{re.escape(field_id)}"[^>]*>.*?</label>',
        markup,
        re.DOTALL,
    )
    assert match is not None, f"no label for {field_id!r}"
    return match.group(0)


def _rules_block(markup: str) -> str:
    """Return the standalone "Reglas a considerar" list (UIX-126)."""
    match = re.search(
        r'<ul\b[^>]*\bid="password-rules"[^>]*>.*?</ul>',
        markup,
        re.DOTALL,
    )
    assert match is not None, "no password rules block"
    return match.group(0)


def _input_tag(markup: str, field_id: str) -> str:
    """Return the whole ``<input>`` that carries ``field_id``."""
    match = re.search(
        rf'<input\b[^>]*\bid="{re.escape(field_id)}"[^>]*>',
        markup,
        re.DOTALL,
    )
    assert match is not None, f"no input with id {field_id!r}"
    return match.group(0)


def _error_text(markup: str, field_id: str) -> str:
    """Return the rendered message inside ``field_id``'s error slot."""
    match = re.search(
        rf'<p\b[^>]*\bid="{re.escape(field_id)}-error"[^>]*>(.*?)</p>',
        markup,
        re.DOTALL,
    )
    assert match is not None, f"no error slot for {field_id!r}"
    return match.group(1).strip()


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


class TestProfilePasswordCardErgonomics:
    """UIX-124: required markers, bullet requirements and client wiring."""

    def test_get_should_mark_every_password_field_as_required(self) -> None:
        user = cast(User, VendorFactory())

        markup = screen_markup(signed_in_as(user).get(_url()))

        for field_id in ("id_old_password", "id_new_password1", "id_new_password2"):
            label = _label_for(markup, field_id)
            assert '<span class="text-red-500" aria-hidden="true">*</span>' in label, (
                f"{field_id} label has no required marker"
            )

    def test_get_should_render_the_requirements_as_an_independent_block(
        self,
    ) -> None:
        user = cast(User, VendorFactory())

        markup = screen_markup(signed_in_as(user).get(_url()))
        rules = _rules_block(markup)

        assert "Reglas a considerar" in markup
        assert (
            'class="list-disc pl-4 space-y-0.5 text-xs text-gray-500 mt-1.5"' in rules
        )
        assert rules.count("<li>") == 4
        assert "No uses tu correo electrónico, nombre o apellido" in rules
        assert "La contraseña debe tener al menos 15 caracteres." in rules
        assert "Evita contraseñas comunes o fáciles de adivinar." in rules
        assert "Evita secuencias o caracteres repetidos." in rules
        # UIX-126 keeps the policy order explicit: length, similarity,
        # common-password and repetition.
        assert (
            rules.index("al menos 15 caracteres")
            < rules.index("No uses tu correo electrónico")
            < rules.index("Evita contraseñas comunes")
            < rules.index("Evita secuencias")
        )
        assert "hidden" not in rules.split(">", 1)[0]
        # The block is not the field's help slot.
        assert "data-password-help" not in rules
        assert "id_new_password1-help" not in markup

    def test_get_should_describe_the_new_password_with_rules_and_error_slots(
        self,
    ) -> None:
        user = cast(User, VendorFactory())

        markup = screen_markup(signed_in_as(user).get(_url()))
        input_tag = _input_tag(markup, "id_new_password1")

        assert 'aria-describedby="password-rules id_new_password1-error"' in input_tag

    def test_get_should_wire_the_profile_card_in_the_shared_script(self) -> None:
        user = cast(User, VendorFactory())

        markup = screen_markup(signed_in_as(user).get(_url()))

        assert "data-password-change" in markup
        assert 'data-password-min-length="15"' in markup
        assert (
            'data-password-length-message="La contraseña debe tener al menos '
            '15 caracteres."' in markup
        )
        assert "wirePasswordForm(profileForm, 'old_password');" in markup
        # UIX-130: the profile delegates the whole submit validation to the
        # server, so the current-password error and New's policy error arrive
        # in one render. The reset card keeps its local checks.
        assert (
            "var serverAuthoritative = form.matches('[data-password-change]');"
            in markup
        )
        assert "if (serverAuthoritative) {" in markup
        assert markup.index("if (serverAuthoritative) {") < markup.index(
            "if (first.value === '')"
        )
        assert "if (second.value === '')" in markup
        assert "first.getAttribute('aria-invalid')" in markup


class TestProfilePasswordDraftScript:
    """UIX-126: a rejected POST keeps the typed draft in browser memory."""

    def test_get_should_ship_the_draft_singleton(self) -> None:
        user = cast(User, VendorFactory())

        script = _draft_script(screen_markup(signed_in_as(user).get(_url())))

        assert "window.SnacksalesProfilePasswordDraft" in script
        assert "window.SnacksalesProfilePasswordDraft = { values: null };" in script
        assert "install();" in script

    def test_draft_should_be_memory_only(self) -> None:
        user = cast(User, VendorFactory())

        script = _draft_script(screen_markup(signed_in_as(user).get(_url())))

        assert "sessionStorage" not in script
        assert "localStorage" not in script

    def test_draft_should_be_captured_before_a_real_request(self) -> None:
        user = cast(User, VendorFactory())

        script = _draft_script(screen_markup(signed_in_as(user).get(_url())))

        assert "document.addEventListener('htmx:beforeRequest'" in script
        assert "remember(form);" in script
        assert "DRAFT_FIELDS = ['new_password1', 'new_password2']" in script

    def test_draft_should_restore_only_new_fields(self) -> None:
        user = cast(User, VendorFactory())

        script = _draft_script(screen_markup(signed_in_as(user).get(_url())))

        assert "document.addEventListener('htmx:afterSwap', restore);" in script
        assert "if (!form || !hasAnyPasswordError(form))" in script
        assert "DRAFT_FIELDS.forEach(function (name)" in script
        assert (
            "ERROR_FIELDS = ['old_password', 'new_password1', 'new_password2']"
            in script
        )
        assert "field.value = draft[name] || '';" in script

    def test_draft_should_be_discarded_on_errors(self) -> None:
        user = cast(User, VendorFactory())

        script = _draft_script(screen_markup(signed_in_as(user).get(_url())))

        assert "document.addEventListener('htmx:responseError'" in script
        assert "document.addEventListener('htmx:sendError'" in script
        assert script.count("discard();") >= 2


class TestProfilePasswordVisibilityScript:
    """UIX-128: the eye state survives only the validation error render."""

    def test_get_should_ship_the_visibility_singleton(self) -> None:
        user = cast(User, VendorFactory())

        script = _visibility_script(screen_markup(signed_in_as(user).get(_url())))

        assert "var STORAGE_KEY = 'profile_password_visible';" in script
        assert "window.SnacksalesProfilePasswordVisibility" in script
        assert "install();" in script

    def test_visibility_state_should_hold_booleans_only(self) -> None:
        user = cast(User, VendorFactory())

        script = _visibility_script(screen_markup(signed_in_as(user).get(_url())))

        assert "field.type === 'text'" in script
        assert "FIELD_NAMES = ['new_password1', 'new_password2']" in script
        assert "field.value" not in script
        assert "JSON.stringify(state)" in script

    def test_visibility_should_restore_on_error_and_clear_immediately(self) -> None:
        user = cast(User, VendorFactory())

        script = _visibility_script(screen_markup(signed_in_as(user).get(_url())))

        assert "document.addEventListener('htmx:beforeRequest'" in script
        assert "document.addEventListener('htmx:afterSwap', applyState);" in script
        assert "if (!form || !hasPasswordError(form))" in script
        assert "clearState();" in script
        assert script.index("clearState();") < script.index(
            "revealRepeatedly(state, 0);"
        )
        assert "window.Alpine.$data(root)" in script
        assert "data.show = true;" in script
        assert "attempt < 30" in script

    def test_visibility_should_be_cleared_on_success_errors_and_reload(self) -> None:
        user = cast(User, VendorFactory())

        script = _visibility_script(screen_markup(signed_in_as(user).get(_url())))

        assert "document.addEventListener('htmx:responseError'" in script
        assert "document.addEventListener('htmx:sendError'" in script
        assert "document.addEventListener('DOMContentLoaded', clearState" in script
        assert "document.readyState !== 'loading'" in script


class TestProfilePasswordValidationOrder:
    """The New password is validated before its confirmation (UIX-124)."""

    def test_post_when_both_new_fields_are_blank_should_report_only_new(self) -> None:
        user = cast(User, VendorFactory())

        response = signed_in_as(user).post(
            _url(), data=_password_data(new1="", new2="")
        )

        form = response.context["password_form"]
        assert list(form.errors["new_password1"]) == ["Este campo es obligatorio."]
        assert "new_password2" not in form.errors
        assert 'aria-invalid="true"' in _input_tag(
            screen_markup(response), "id_new_password1"
        )
        assert 'aria-invalid="true"' not in _input_tag(
            screen_markup(response), "id_new_password2"
        )

    def test_post_when_new_is_short_and_confirmation_empty_should_report_only_new(
        self,
    ) -> None:
        user = cast(User, VendorFactory())

        response = signed_in_as(user).post(
            _url(), data=_password_data(new1="corta", new2="")
        )

        form = response.context["password_form"]
        assert list(form.errors["new_password1"]) == [
            "La contraseña debe tener al menos 15 caracteres."
        ]
        assert "new_password2" not in form.errors

    def test_post_when_new_is_valid_and_confirmation_empty_should_report_confirm(
        self,
    ) -> None:
        user = cast(User, VendorFactory())

        response = signed_in_as(user).post(_url(), data=_password_data(new2=""))

        form = response.context["password_form"]
        assert "new_password1" not in form.errors
        assert list(form.errors["new_password2"]) == ["Este campo es obligatorio."]
        assert response.context["password_mismatch"] is False

    def test_post_when_passwords_mismatch_should_paint_both_and_message_confirm(
        self,
    ) -> None:
        user = cast(User, VendorFactory())

        response = signed_in_as(user).post(
            _url(), data=_password_data(new2="OtraClaveDistinta2026")
        )
        markup = screen_markup(response)

        assert response.context["password_mismatch"] is True
        for field_id in ("id_new_password1", "id_new_password2"):
            tag = _input_tag(markup, field_id)
            assert 'aria-invalid="true"' in tag
            assert 'data-password-mismatch="true"' in tag
        assert "Los dos campos de contraseña no coinciden." in markup
        # The sentence belongs to the confirmation field; New has no message
        # of its own, and the independent rules stay visible (UIX-126).
        assert 'id="id_new_password1-error"' in markup
        assert "hidden" not in _rules_block(markup).split(">", 1)[0]

    def test_post_when_new_is_short_and_common_should_render_one_priority_message(
        self,
    ) -> None:
        """UIX-126: a failing password shows one sentence, length first."""
        user = cast(User, VendorFactory())

        response = signed_in_as(user).post(
            _url(), data=_password_data(new1="a", new2="a")
        )
        form = response.context["password_form"]
        messages = list(form.errors["new_password1"])
        markup = screen_markup(response)

        assert messages[0] == "La contraseña debe tener al menos 15 caracteres."
        assert (
            "Esta contraseña es muy común o fácil de adivinar; elige otra." in messages
        )
        assert _error_text(markup, "id_new_password1") == messages[0]
        assert (
            "Esta contraseña es muy común o fácil de adivinar; elige otra."
            not in _rules_block(markup)
        )
        assert "Reglas a considerar" in markup
        assert "hidden" not in _rules_block(markup).split(">", 1)[0]

    def test_post_when_only_confirmation_is_filled_should_report_only_new(
        self,
    ) -> None:
        user = cast(User, VendorFactory())

        response = signed_in_as(user).post(
            _url(), data=_password_data(new1="", new2="aod")
        )

        form = response.context["password_form"]
        assert list(form.errors["new_password1"]) == ["Este campo es obligatorio."]
        assert "new_password2" not in form.errors

    def test_post_when_old_is_wrong_and_new_is_common_should_not_report_mismatch(
        self,
    ) -> None:
        user = cast(User, VendorFactory())

        response = signed_in_as(user).post(
            _url(),
            data=_password_data(
                old=WRONG_OLD_PASSWORD,
                new1="12345678900987654321",
                new2="OtraClaveDistinta2026",
            ),
        )

        form = response.context["password_form"]
        assert "old_password" in form.errors
        assert list(form.errors["new_password1"]) == [
            "Esta contraseña es muy común o fácil de adivinar; elige otra."
        ]
        assert "new_password2" not in form.errors
        assert response.context["password_mismatch"] is False

    def test_post_when_old_is_wrong_and_new_is_short_should_report_both(
        self,
    ) -> None:
        """UIX-130: one server cycle reports both independent errors."""
        user = cast(User, VendorFactory())

        response = signed_in_as(user).post(
            _url(),
            data=_password_data(
                old=WRONG_OLD_PASSWORD,
                new1="corta",
                new2="corta",
            ),
        )

        form = response.context["password_form"]
        assert "old_password" in form.errors
        assert list(form.errors["new_password1"]) == [
            "La contraseña debe tener al menos 15 caracteres."
        ]
        assert "new_password2" not in form.errors
        markup = screen_markup(response)
        assert _error_text(markup, "id_old_password")
        assert (
            _error_text(markup, "id_new_password1")
            == "La contraseña debe tener al menos 15 caracteres."
        )

    def test_post_when_new_is_repetitive_and_confirmation_differs_should_not_mismatch(
        self,
    ) -> None:
        user = cast(User, VendorFactory())

        response = signed_in_as(user).post(
            _url(),
            data=_password_data(
                new1="aaaaaaaaaaaaaaa",
                new2="OtraClaveDistinta2026",
            ),
        )

        form = response.context["password_form"]
        assert list(form.errors["new_password1"]) == [
            "Esta contraseña es demasiado repetitiva o predecible; elige otra."
        ]
        assert "new_password2" not in form.errors
        assert response.context["password_mismatch"] is False

    def test_post_when_old_password_is_blank_should_not_change_anything(self) -> None:
        user = cast(User, VendorFactory())

        response = signed_in_as(user).post(_url(), data=_password_data(old=""))
        user.refresh_from_db()

        assert response.status_code == 200
        assert "obligatorio" in screen_markup(response)
        assert user.check_password(DEFAULT_PASSWORD)
        assert not _password_audit_rows(user)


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

    def test_post_when_valid_should_auto_dismiss_both_messages(self) -> None:
        """UIX-127: the green success and the blue information both fade."""
        user = cast(User, VendorFactory())
        http = signed_in_as(user)

        http.post(_url(), data=_password_data())
        markup = screen_markup(http.get(_url()))

        assert SUCCESS_MESSAGE in markup
        assert INFO_MESSAGE in markup
        assert markup.count('data-auto-dismiss="4000"') == 2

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
