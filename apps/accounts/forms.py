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
    """Login form using email instead of username."""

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
            username = self.cleaned_data.get("username")
            password = self.cleaned_data.get("password")

            if username and password:
                try:
                    user = User.objects.get(email=username)
                    if user.check_password(password) and not user.is_active:
                        self._inactive_user = user
                except User.DoesNotExist:
                    pass
            raise

    @property
    def inactive_user(self) -> User | None:  # noqa: D102
        return self._inactive_user
