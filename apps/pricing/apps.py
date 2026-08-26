"""App configuration for the pricing module."""

from django.apps import AppConfig


class PricingConfig(AppConfig):
    """Django application configuration for pricing."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.pricing"
    verbose_name = "Listas de precios"
