"""App configuration for the accounts module."""

from django.apps import AppConfig


class AccountsConfig(AppConfig):
    """Django application configuration for accounts."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.accounts"
    verbose_name = "Cuentas"
