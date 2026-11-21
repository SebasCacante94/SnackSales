"""UIX-121: the reset flow uses inline errors and a focused Caps Lock hint.

The suite has no browser, so what is pinned here is the server-rendered
contract and the explicit behavior of the shared script: ``novalidate`` on
both forms, one message slot per field, the UIX-090 email microcopy, the
shared slot the confirmation script writes into, and the Caps Lock hint
gated on the field that owns focus.
"""

from __future__ import annotations

import re
from typing import cast

import pytest
from django.contrib.auth.tokens import default_token_generator
from django.test import Client
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from apps.accounts.models import User
from apps.accounts.tests.factories import VendorFactory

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
            assert f'aria-describedby="{field_id}-error"' in _input_tag(html, field_id)
            assert 'aria-invalid="true"' not in _input_tag(html, field_id)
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
            {"new_password1": "newpass-one", "new_password2": "newpass-two"},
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

    def test_confirm_when_a_password_is_blank_should_render_the_required_message(
        self,
    ) -> None:
        user = cast(User, VendorFactory())
        client, path = _confirm_path(user)

        response = client.post(path, {"new_password1": "", "new_password2": ""})

        assert response.status_code == 200
        html = response.content.decode()
        assert _error_text(html, "id_new_password1").strip() == (
            "Este campo es obligatorio."
        )
        assert _error_text(html, "id_new_password2").strip() == (
            "Este campo es obligatorio."
        )
        assert 'aria-invalid="true"' in _input_tag(html, "id_new_password1")
        assert 'aria-invalid="true"' in _input_tag(html, "id_new_password2")
        assert 'data-password-mismatch="true"' not in _input_tag(
            html, "id_new_password1"
        )

    def test_confirm_should_validate_a_mismatch_before_posting(self) -> None:
        user = cast(User, VendorFactory())
        client, path = _confirm_path(user)
        html = client.get(path).content.decode()

        assert "confirmForm.addEventListener('submit'" in html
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

    def test_confirm_should_never_echo_a_submitted_password(self) -> None:
        user = cast(User, VendorFactory())
        client, path = _confirm_path(user)

        response = client.post(
            path,
            {"new_password1": "secret-one", "new_password2": "secret-two"},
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
