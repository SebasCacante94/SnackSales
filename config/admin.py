"""Admin app configuration installing the superuser-only Admin site (ADR 0014).

This module is intentionally kept separate from
:mod:`apps.accounts.admin_site`, which holds the site and login form. Django
imports the AppConfig module while the app registry is still loading, and the
site module imports Django's admin forms (which import the auth models); that
would raise ``AppRegistryNotReady``. Only the ``default_site`` string seam is
referenced here, and the site class is imported lazily when the default Admin
site is first accessed.

Referencing this config from ``INSTALLED_APPS`` in place of
``django.contrib.admin`` keeps the app ``name`` (and therefore the ``admin``
namespace and every existing registration) unchanged.
"""

from django.contrib.admin.apps import AdminConfig


class SnackSalesAdminConfig(AdminConfig):
    """Install ``SnackSalesAdminSite`` as the default Admin site."""

    default_site = "apps.accounts.admin_site.SnackSalesAdminSite"
