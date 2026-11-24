"""UIX-121: the reset flow uses inline errors and a focused Caps Lock hint.

The suite has no browser, so what is pinned here is the server-rendered
contract and the explicit behavior of the shared script: ``novalidate`` on
both forms, one message slot per field, the UIX-090 email microcopy, the
shared slot the confirmation script writes into, and the Caps Lock hint
gated on the field that owns focus.
"""

from __future__ import annotations

import re
from typing import Any, cast

import pytest
from django.contrib.auth.tokens import default_token_generator
from django.test import Client
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from apps.accounts.models import User
from apps.accounts.password_policy import PASSWORD_HELP_TEXT
from apps.accounts.tests.factories import VendorFactory
from apps.audit.models import AuditLog
from tests.sessions import DEFAULT_PASSWORD

pytestmark = pytest.mark.django_db


def _input_tag(markup: str, field_id: str) -> str:
    """Return the opening tag of the input whose ``id`` is ``field_id``."""
    match = re.search(
        rf'<input\b[^>]*\bid="{re.escape(field_id)}"[^>]*>', markup, re.DOTALL
    )
    assert match is not None, f"no input with id={field_id!r} in the markup"
    return match.group(0)


def _error_text(markup: str, field_id: str) -> str:
    """Return the rendered content of one field's message slot."""
    match = re.search(
        rf'<p\b[^>]*\bid="{re.escape(field_id)}-error"[^>]*>(.*?)</p>',
        markup,
        re.DOTALL,
    )
    assert match is not None, f"no message slot for {field_id!r} in the markup"
    return match.group(1)


def _help_tag(markup: str, field_id: str) -> str:
    """Return the opening tag of one field's help line."""
    match = re.search(
        rf'<p\b[^>]*\bid="{re.escape(field_id)}-help"[^>]*>',
        markup,
        re.DOTALL,
    )
    assert match is not None, f"no help line for {field_id!r} in the markup"
    return match.group(0)


def _confirm_path(user: User) -> tuple[Client, str]:
    """Open a real reset link and return the client and the form's own path.

    Django redirects the token URL to the ``set-password/`` URL and only then
    renders the form; posting to the pre-redirect URL would fail. The final
    request path is the one the form itself posts to.
    """
    client = Client()
    url = reverse(
        "accounts:password_reset_confirm",
        kwargs={
            "uidb64": urlsafe_base64_encode(force_bytes(user.pk)),
            "token": default_token_generator.make_token(user),
        },
    )
    response = client.get(url, follow=True)
    assert response.status_code == 200
    return client, response.request["PATH_INFO"]


class TestPasswordResetRequestInlineErrors:
    """``/restablecer-contrasena/`` never relies on a native bubble."""

    def test_request_should_disable_native_validation_and_ship_one_slot(self) -> None:
        html = Client().get(reverse("accounts:password_reset")).content.decode()

        form = re.search(r"<form\b[^>]*\bdata-reset-request[^>]*>", html)
        assert form is not None
        assert "novalidate" in form.group(0)
        assert 'id="id_email-error"' in html
        assert 'role="alert"' in html
        assert 'aria-describedby="id_email-error"' in _input_tag(html, "id_email")

    def test_request_when_email_is_blank_should_render_the_field_copy_inline(
        self,
    ) -> None:
        response = Client().post(reverse("accounts:password_reset"), {"email": ""})

        assert response.status_code == 200
        html = response.content.decode()
        assert _error_text(html, "id_email") == (
            "El correo electrónico es obligatorio."
        )
        assert 'aria-invalid="true"' in _input_tag(html, "id_email")

    def test_request_when_email_is_malformed_should_keep_the_value_and_copy(
        self,
    ) -> None:
        response = Client().post(reverse("accounts:password_reset"), {"email": "g"})

        assert response.status_code == 200
        html = response.content.decode()
        assert _error_text(html, "id_email") == (
            "Ingresa un correo electrónico válido."
        )
        assert 'value="g"' in _input_tag(html, "id_email")

    def test_request_should_keep_the_error_slot_for_the_client_script(self) -> None:
        html = Client().get(reverse("accounts:password_reset")).content.decode()

        assert 'id="id_email-error"' in html
        assert "data-reset-request" in html
        assert "requestForm.addEventListener('submit'" in html
        assert "input.validity.valid" in html
        assert "El correo electrónico es obligatorio." in html

    def test_request_should_add_vertical_air_to_the_card(self) -> None:
        html = Client().get(reverse("accounts:password_reset")).content.decode()

        assert "leading-relaxed mb-6" in html
        assert "space-y-5" in html
        assert "mt-6 text-center" in html


class TestPasswordResetConfirmInlineErrors:
    """The set-password screen shares one slot between server and client."""

    def test_confirm_should_render_a_hidden_shared_slot_for_both_fields(self) -> None:
        user = cast(User, VendorFactory())
        _client, path = _confirm_path(user)
        html = _client.get(path).content.decode()

        form = re.search(r"<form\b[^>]*\bdata-reset-confirm[^>]*>", html)
        assert form is not None
        assert "novalidate" in form.group(0)
        for field_id in ("id_new_password1", "id_new_password2"):
            tag = _input_tag(html, field_id)
            describedby = re.search(r'aria-describedby="([^"]+)"', tag)
            assert describedby is not None
            assert f"{field_id}-error" in describedby.group(1).split()
            assert 'aria-invalid="true"' not in tag
            assert f'id="{field_id}-error"' in html
            assert re.search(
                rf'<p\b[^>]*\bid="{field_id}-error"[^>]*\bhidden\b',
                html,
                re.DOTALL,
            )

    def test_confirm_when_passwords_mismatch_should_render_one_inline_message(
        self,
    ) -> None:
        user = cast(User, VendorFactory())
        client, path = _confirm_path(user)

        response = client.post(
            path,
            {
                "new_password1": "NuevaClaveSegura2026",
                "new_password2": "OtraClaveSegura2026",
            },
        )

        assert response.status_code == 200
        html = response.content.decode()
        assert _error_text(html, "id_new_password2").strip() == (
            "Los dos campos de contraseña no coinciden."
        )
        # UIX-122: the mismatch belongs to the pair, so both inputs are red
        # but only the confirmation field carries the sentence.
        for field_id in ("id_new_password1", "id_new_password2"):
            tag = _input_tag(html, field_id)
            assert 'aria-invalid="true"' in tag
            assert 'data-password-mismatch="true"' in tag
        assert _error_text(html, "id_new_password1").strip() == ""
        # The new password is valid; the mismatch belongs to confirmation, so
        # the policy help stays visible under New.
        assert re.search(r"\bhidden\b", _help_tag(html, "id_new_password1")) is None

    def test_confirm_when_both_passwords_are_blank_should_report_only_new_password(
        self,
    ) -> None:
        """BUG-115 / UIX-123: New is validated before the confirmation."""
        user = cast(User, VendorFactory())
        client, path = _confirm_path(user)

        response = client.post(path, {"new_password1": "", "new_password2": ""})

        assert response.status_code == 200
        html = response.content.decode()
        assert _error_text(html, "id_new_password1").strip() == (
            "Este campo es obligatorio."
        )
        assert _error_text(html, "id_new_password2").strip() == ""
        assert 'aria-invalid="true"' in _input_tag(html, "id_new_password1")
        assert 'aria-invalid="true"' not in _input_tag(html, "id_new_password2")
        assert re.search(r"\bhidden\b", _help_tag(html, "id_new_password1"))
        assert 'data-password-mismatch="true"' not in _input_tag(
            html, "id_new_password1"
        )

    def test_confirm_when_only_confirmation_is_filled_should_report_only_new(
        self,
    ) -> None:
        user = cast(User, VendorFactory())
        client, path = _confirm_path(user)

        response = client.post(path, {"new_password1": "", "new_password2": "aod"})

        assert response.status_code == 200
        html = response.content.decode()
        assert _error_text(html, "id_new_password1").strip() == (
            "Este campo es obligatorio."
        )
        assert _error_text(html, "id_new_password2").strip() == ""
        assert 'aria-invalid="true"' not in _input_tag(html, "id_new_password2")

    def test_confirm_when_new_is_invalid_and_confirmation_empty_should_report_new(
        self,
    ) -> None:
        user = cast(User, VendorFactory())
        client, path = _confirm_path(user)

        response = client.post(path, {"new_password1": "aod", "new_password2": ""})

        assert response.status_code == 200
        html = response.content.decode()
        assert _error_text(html, "id_new_password1").strip() == (
            "La contraseña debe tener al menos 15 caracteres."
        )
        assert _error_text(html, "id_new_password2").strip() == ""
        assert 'aria-invalid="true"' not in _input_tag(html, "id_new_password2")

    def test_confirm_when_new_is_common_and_confirmation_empty_should_report_new(
        self,
    ) -> None:
        user = cast(User, VendorFactory())
        client, path = _confirm_path(user)

        response = client.post(
            path,
            {"new_password1": "12345678900987654321", "new_password2": ""},
        )

        assert response.status_code == 200
        html = response.content.decode()
        assert _error_text(html, "id_new_password1").strip() == (
            "Esta contraseña es muy común o fácil de adivinar; elige otra."
        )
        assert _error_text(html, "id_new_password2").strip() == ""
        assert 'aria-invalid="true"' not in _input_tag(html, "id_new_password2")

    def test_confirm_when_new_is_valid_and_confirmation_empty_should_report_confirm(
        self,
    ) -> None:
        user = cast(User, VendorFactory())
        client, path = _confirm_path(user)

        response = client.post(
            path,
            {"new_password1": "murcielago verde", "new_password2": ""},
        )

        assert response.status_code == 200
        html = response.content.decode()
        assert _error_text(html, "id_new_password1").strip() == ""
        assert _error_text(html, "id_new_password2").strip() == (
            "Este campo es obligatorio."
        )
        assert 'aria-invalid="true"' in _input_tag(html, "id_new_password2")
        assert re.search(r"\bhidden\b", _help_tag(html, "id_new_password1")) is None

    def test_confirm_should_validate_a_mismatch_before_posting(self) -> None:
        user = cast(User, VendorFactory())
        client, path = _confirm_path(user)
        html = client.get(path).content.decode()

        assert "function wirePasswordForm(form, oldPasswordName)" in html
        assert "wirePasswordForm(resetForm);" in html
        assert "form.addEventListener('submit'" in html
        assert "first.value !== second.value" in html
        assert "markMismatch(first, second)" in html
        assert "first.setAttribute('aria-invalid', 'true')" in html
        assert "data-password-mismatch" in html
        assert "editPassword(first, second)" in html
        assert "editPassword(second, first)" in html
        assert "var ERROR_CLASSES = [" in html
        assert "input.classList.remove(name);" in html
        assert "input.classList.add('border-gray-300');" in html
        assert "event.preventDefault();" in html
        assert "target.focus();" not in html
        assert "second.focus();" in html
        # BUG-115 / UIX-123: New is checked before the confirmation.
        assert html.index("Array.from(first.value).length") < html.index(
            "second.value === ''"
        )
        assert html.index("first.getAttribute('aria-invalid')") < html.index(
            "second.value === ''"
        )
        assert "hideHelp(first);" in html

    def test_confirm_should_never_echo_a_submitted_password(self) -> None:
        user = cast(User, VendorFactory())
        client, path = _confirm_path(user)

        response = client.post(
            path,
            {
                "new_password1": "NuevaClaveSecreta2026",
                "new_password2": "OtraClaveSecreta2026",
            },
        )
        html = response.content.decode()

        assert 'value="secret-one"' not in html
        assert 'value="secret-two"' not in html


class TestResetCapsLockHint:
    """Both fields can know the keyboard state; only the focused one shows it."""

    def test_both_fields_should_gate_the_hint_on_their_own_focus(self) -> None:
        user = cast(User, VendorFactory())
        _client, path = _confirm_path(user)
        html = _client.get(path).content.decode()

        assert html.count('x-show="capsLock && focused"') == 2
        assert html.count('@focus="focused = true"') == 2
        assert html.count('@blur="focused = false"') == 2

    def test_the_hint_should_not_be_bound_to_focusin(self) -> None:
        user = cast(User, VendorFactory())
        _client, path = _confirm_path(user)
        html = _client.get(path).content.decode()

        assert "@focusin.window" not in html


class TestPasswordResetPolicy:
    """The reset form enforces the runtime policy.

    BUG-114 / SEC-001 covers the NIST/OWASP rules: a 15-character minimum, no
    common or account-derived password, no obvious repetition or sequence, no
    composition rule, no maximum length, no strip, and no paste block.
    BUG-115 / UIX-123 makes the help line disappear for any own error in the
    new password, not just the length error, and keeps a pure mismatch out of
    that decision because the new password itself is valid.
    """

    def _post(
        self,
        client: Client,
        path: str,
        password: str,
        confirmation: str | None = None,
    ) -> Any:
        return client.post(
            path,
            {
                "new_password1": password,
                "new_password2": (password if confirmation is None else confirmation),
            },
        )

    def _assert_rejected(
        self,
        user: User,
        password: str,
        expected_message: str,
        *,
        help_hidden: bool,
    ) -> None:
        client, path = _confirm_path(user)

        response = self._post(client, path, password)

        assert response.status_code == 200
        html = response.content.decode()
        assert _error_text(html, "id_new_password1").strip() == expected_message
        assert _error_text(html, "id_new_password2").strip() == ""
        assert 'aria-invalid="true"' in _input_tag(html, "id_new_password1")
        help_tag = _help_tag(html, "id_new_password1")
        assert (re.search(r"\bhidden\b", help_tag) is not None) is help_hidden
        assert password not in html
        user.refresh_from_db()
        assert user.check_password(DEFAULT_PASSWORD)
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.USER_UPDATED,
                entity_type="accounts.user",
                entity_id=user.pk,
            ).count()
            == 0
        )

    def test_confirm_should_render_one_help_line_under_new_password(self) -> None:
        user = cast(User, VendorFactory())
        client, path = _confirm_path(user)

        html = client.get(path).content.decode()

        assert html.count(PASSWORD_HELP_TEXT) == 1
        help_tag = _help_tag(html, "id_new_password1")
        assert "text-xs text-gray-500 leading-relaxed" in help_tag
        assert re.search(r"\bhidden\b", help_tag) is None
        assert html.index('id="id_new_password1-help"') < html.index(
            'name="new_password2"'
        )
        assert (
            'aria-describedby="id_new_password1-help id_new_password1-error"'
            in _input_tag(html, "id_new_password1")
        )
        assert 'aria-describedby="id_new_password2-error"' in _input_tag(
            html, "id_new_password2"
        )
        assert "id_new_password2-help" not in html

    def test_confirm_when_password_is_too_short_should_hide_the_help(self) -> None:
        user = cast(User, VendorFactory())

        self._assert_rejected(
            user,
            "a" * 14,
            "La contraseña debe tener al menos 15 caracteres.",
            help_hidden=True,
        )

    def test_confirm_when_password_is_common_should_hide_the_help(self) -> None:
        user = cast(User, VendorFactory())

        self._assert_rejected(
            user,
            "12345678900987654321",
            "Esta contraseña es muy común o fácil de adivinar; elige otra.",
            help_hidden=True,
        )

    def test_confirm_when_password_is_repetitive_should_reject(self) -> None:
        user = cast(User, VendorFactory())

        self._assert_rejected(
            user,
            "aaaaaaaaaaaaaaa",
            "Esta contraseña es demasiado repetitiva o predecible; elige otra.",
            help_hidden=True,
        )

    def test_confirm_when_password_has_a_long_run_should_reject(self) -> None:
        """BUG-115 / UIX-123: a long embedded run is still repetitive."""
        user = cast(User, VendorFactory())

        self._assert_rejected(
            user,
            "ana" + "a" * 30,
            "Esta contraseña es demasiado repetitiva o predecible; elige otra.",
            help_hidden=True,
        )

    def test_confirm_when_password_is_a_numeric_sequence_should_reject(self) -> None:
        user = cast(User, VendorFactory())

        self._assert_rejected(
            user,
            "123456789012345",
            "Esta contraseña es demasiado repetitiva o predecible; elige otra.",
            help_hidden=True,
        )

    def test_confirm_when_password_is_the_email_should_reject(self) -> None:
        user = cast(User, VendorFactory())

        self._assert_rejected(
            user,
            user.email,
            "No puedes utilizar tu correo electrónico o nombre de usuario "
            "como contraseña.",
            help_hidden=True,
        )

    def test_confirm_when_numeric_password_is_unpredictable_should_accept(
        self,
    ) -> None:
        user = cast(User, VendorFactory())
        client, path = _confirm_path(user)
        password = "739205184637291"

        response = self._post(client, path, password)

        assert response.status_code == 302
        user.refresh_from_db()
        assert user.check_password(password)
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.USER_UPDATED,
                entity_type="accounts.user",
                entity_id=user.pk,
                field="password",
            ).count()
            == 1
        )

    def test_confirm_when_password_has_spaces_and_unicode_should_accept(
        self,
    ) -> None:
        user = cast(User, VendorFactory())
        client, path = _confirm_path(user)
        password = "  frase con espacios y ñandú  "

        response = self._post(client, path, password)

        assert response.status_code == 302
        user.refresh_from_db()
        assert user.check_password(password)

    def test_confirm_when_password_is_longer_than_sixty_four_should_accept(
        self,
    ) -> None:
        user = cast(User, VendorFactory())
        client, path = _confirm_path(user)
        password = (
            "Esta es una frase larga y segura con espacios, acentos y "
            "símbolos: ñandú 2026!"
        )
        assert len(password) >= 64

        response = self._post(client, path, password)

        assert response.status_code == 302
        user.refresh_from_db()
        assert user.check_password(password)

    def test_confirm_when_password_is_a_lowercase_passphrase_should_accept(
        self,
    ) -> None:
        user = cast(User, VendorFactory())
        client, path = _confirm_path(user)
        password = "murcielago verde"

        response = self._post(client, path, password)

        assert response.status_code == 302
        user.refresh_from_db()
        assert user.check_password(password)

    def test_confirm_should_allow_paste_and_an_uncapped_length(self) -> None:
        user = cast(User, VendorFactory())
        client, path = _confirm_path(user)

        html = client.get(path).content.decode()

        for field_id in ("id_new_password1", "id_new_password2"):
            tag = _input_tag(html, field_id)
            assert "onpaste" not in tag
            assert "maxlength" not in tag

    def test_confirm_should_ship_the_client_length_configuration(self) -> None:
        user = cast(User, VendorFactory())
        client, path = _confirm_path(user)

        html = client.get(path).content.decode()

        assert 'data-password-min-length="15"' in html
        assert (
            'data-password-length-message="La contraseña debe tener al menos '
            '15 caracteres."' in html
        )
        assert "Array.from(first.value).length < minLength" in html
        assert "hideHelp(first)" in html
        assert "showHelp(first)" in html
        assert "show(first, lengthMessage)" in html
        assert "first.getAttribute('aria-invalid') === 'true'" in html
