"""App configuration for the products module."""

from django.apps import AppConfig


class ProductsConfig(AppConfig):
    """Django application configuration for products."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.products"
    verbose_name = "Productos"
