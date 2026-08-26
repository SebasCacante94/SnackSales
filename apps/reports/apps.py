"""App configuration for the reports module."""

from django.apps import AppConfig


class ReportsConfig(AppConfig):
    """Django application configuration for reports."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.reports"
    verbose_name = "Reportes"
