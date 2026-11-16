"""Application configuration for the company identity domain."""

from django.apps import AppConfig


class CompanyConfig(AppConfig):
    """Own the company identity configuration and its future logo singleton."""

    name = "apps.company"
    verbose_name = "Empresa"
