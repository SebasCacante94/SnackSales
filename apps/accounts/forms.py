"""Django Forms for the accounts application."""

from django import forms
from django.contrib.auth.forms import AuthenticationForm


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


class PermissionActionForm(forms.Form):
    """Validate one permission-management action from the per-row mini-forms.

    The permission screen posts one small form per catalog row carrying the
    affected codename and the clicked action; this form rejects anything
    that is not a well-formed grant/revoke/restore before the service is
    reached. It validates shape only - permission semantics stay in the
    accounts permission services (AGENTS.md dependency rules).
    """

    permission = forms.CharField(
        max_length=100,
        widget=forms.HiddenInput,
    )
    action = forms.ChoiceField(
        choices=(
            ("grant", "grant"),
            ("revoke", "revoke"),
            ("restore", "restore"),
        ),
        widget=forms.HiddenInput,
    )
