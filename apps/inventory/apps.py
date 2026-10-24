"""App configuration for the inventory module."""

from django.apps import AppConfig


class InventoryConfig(AppConfig):
    """Django application configuration for inventory."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.inventory"
    verbose_name = "Inventario"
