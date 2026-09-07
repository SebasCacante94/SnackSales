"""Django Forms for the accounts application."""

from typing import TYPE_CHECKING, Any

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm
from django.core.exceptions import ValidationError
from django.http import HttpRequest

if TYPE_CHECKING:
    from apps.accounts.models import User
else:
    User = get_user_model()


class LoginForm(AuthenticationForm):
    """Login form using email instead of username.

    Overrides ``clean`` solely to detect inactive users after
    ``authenticate()`` returns ``None``.  On the happy path no
    extra query is performed, ``super().clean()`` handles everything.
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

    def __init__(  # noqa: D107
        self,
        request: HttpRequest | None = None,
        *args: Any,
        **kwargs: Any,
    ) -> None:
        super().__init__(request, *args, **kwargs)
        self._inactive_user: User | None = None

    def clean(self) -> dict[str, Any]:  # noqa: D102
        try:
            return super().clean()
        except ValidationError:
            self._check_inactive_user()
            raise

    def _check_inactive_user(self) -> None:
        """Detect an inactive user after failed authentication.

        Only queries the database when authentication has already failed,
        so the happy path (valid credentials + active user) pays no extra
        cost.  ``check_password`` is called to distinguish *inactive +
        correct password* (show inactive message) from *inactive + wrong
        password* (show generic message).
        """
        username = self.cleaned_data.get("username")
        password = self.cleaned_data.get("password")
        if not username or not password:
            return
        try:
            user = User.objects.get(email=username)
        except User.DoesNotExist:
            return
        if not user.is_active and user.check_password(password):
            self._inactive_user = user

    @property
    def inactive_user(self) -> User | None:  # noqa: D102
        return self._inactive_user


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
