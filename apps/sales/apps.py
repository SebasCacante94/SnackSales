"""App configuration for the sales module."""

from django.apps import AppConfig


class SalesConfig(AppConfig):
    """Django application configuration for sales."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.sales"
    verbose_name = "Ventas"
