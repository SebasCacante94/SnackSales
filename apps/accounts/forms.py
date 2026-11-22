"""Django Forms for the accounts application."""

from __future__ import annotations

from typing import Any

from django import forms
from django.contrib.auth.forms import (
    AuthenticationForm,
    PasswordResetForm,
    SetPasswordForm,
)
from django.core.exceptions import ValidationError

from apps.accounts.models import User

INPUT_CLASS = (
    "w-full rounded border border-gray-300 px-3 py-2 text-sm "
    "focus:border-black focus:outline-none focus:ring-1 focus:ring-black"
)


class LoginForm(AuthenticationForm):
    """Login form using email instead of username.

    Only the credential field is redefined; validation is entirely
    Django's. There is deliberately no inactive-account branch: the
    authentication backend already refuses a deactivated user, and the
    view reports every failure with one generic message, so nothing
    here should distinguish *why* authentication failed.
    """

    username = forms.EmailField(
        label="Correo electrónico",
        widget=forms.EmailInput(
            attrs={
                "autofocus": True,
                "autocomplete": "email",
                "placeholder": "correo@ejemplo.com",
            }
        ),
    )


class PasswordResetRequestForm(PasswordResetForm):
    """Reset request form with the project's field-specific email copy.

    Django's stock field renders the generic required sentence and its own
    format wording. UIX-090 established the field-specific microcopy every
    user-facing form uses, and this standalone screen is not an exception.
    Validation remains Django's; only the two visible sentences change.
    """

    email = forms.EmailField(
        label="Correo electrónico",
        max_length=254,
        error_messages={
            "required": "El correo electrónico es obligatorio.",
            "invalid": "Ingresa un correo electrónico válido.",
        },
        widget=forms.EmailInput(attrs={"autocomplete": "email"}),
    )


class AccountSetPasswordForm(SetPasswordForm[User]):
    """Set-password form for the reset and activation link.

    Django attaches every policy failure to ``new_password2`` because its
    stock form validates the second field after checking equality. The reset
    screen follows the agreed UX instead: the policy belongs to the new
    password field, while only the mismatch belongs to the confirmation
    field. Moving the call here also keeps a weak, mismatched pair from
    showing two different complaints at once: the policy error is added
    first, and the equality check then sees no cleaned first password and
    stays silent until the policy is satisfied.

    The confirmation field's native ``required`` flag is relaxed for the
    same reason. Django checks it before form-level ``clean``, which would
    report an empty confirmation even when the new password is empty or
    invalid. The form-level check below adds the same Spanish sentence only
    after ``new_password1`` is valid.
    """

    def __init__(self, user: User, *args: Any, **kwargs: Any) -> None:
        """Keep confirmation optional until the new password is valid."""
        super().__init__(user, *args, **kwargs)
        self.fields["new_password2"].required = False

    def clean(self) -> dict[str, Any]:
        """Validate the new password first, then the confirmation."""
        self.validate_password_for_user(self.user, "new_password1")
        if "new_password1" not in self.cleaned_data:
            return self.cleaned_data
        if not self.cleaned_data.get("new_password2"):
            self.add_error(
                "new_password2",
                ValidationError(
                    str(self.fields["new_password2"].error_messages["required"]),
                    code="required",
                ),
            )
            return self.cleaned_data
        self.validate_passwords("new_password1", "new_password2")
        return self.cleaned_data


class ProfileIdentityForm(forms.Form):
    """Form for the identity card of the "Mi perfil" screen.

    Carries exactly the two fields a User may edit about themselves - Nombre
    and Apellido, both required and stripped (``strip=True`` strips inside
    ``to_python``, before validation, so a whitespace-only value is rejected
    by the built-in required check). Email, ``is_active``,
    ``is_staff``/``is_superuser``, groups and permissions are deliberately
    absent: an adulterated POST carrying them has no field to bind to, so the
    screen can never change them. The narrow shape mirrors the
    ``update_own_profile`` service signature, which is the write barrier
    (ADR 0013) and stays the authority on the non-blank-name invariant.
    """

    first_name = forms.CharField(
        label="Nombre",
        max_length=150,
        strip=True,
        error_messages={"required": "El nombre es obligatorio."},
        widget=forms.TextInput(
            attrs={"class": INPUT_CLASS, "autocomplete": "given-name"}
        ),
    )
    last_name = forms.CharField(
        label="Apellido",
        max_length=150,
        strip=True,
        error_messages={"required": "El apellido es obligatorio."},
        widget=forms.TextInput(
            attrs={"class": INPUT_CLASS, "autocomplete": "family-name"}
        ),
    )


class PermissionActionForm(forms.Form):
    """Validate one permission-toggle action from a per-row mini-form.

    The permission screen posts one small form per eligible row carrying the
    affected codename and the clicked action; this form rejects anything that
    is not a well-formed ``revoke``/``restore`` before the service is reached.
    There is deliberately no ``grant`` action: the screen exposes only the six
    ``Usuario general`` base permissions, so revoking is the only mutation and
    restoring is its exact inverse. It validates shape only - permission
    semantics stay in the accounts permission services (AGENTS.md dependency
    rules).
    """

    permission = forms.CharField(
        max_length=100,
        widget=forms.HiddenInput,
    )
    action = forms.ChoiceField(
        choices=(
            ("revoke", "revoke"),
            ("restore", "restore"),
        ),
        widget=forms.HiddenInput,
    )
