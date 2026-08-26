"""App configuration for the audit module."""

from django.apps import AppConfig


class AuditConfig(AppConfig):
    """Django application configuration for audit."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.audit"
    verbose_name = "Auditoría"
