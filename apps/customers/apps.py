"""App configuration for the customers module."""

from django.apps import AppConfig


class CustomersConfig(AppConfig):
    """Django application configuration for customers."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.customers"
    verbose_name = "Clientes"
