"""Custom template tags for the accounts application.

Provides ``snacksales_home_url`` which resolves to the role-aware
landing page (``accounts:dashboard`` handles Administrador/Vendor branching
internally).
"""

from django import template
from django.urls import reverse

register = template.Library()


@register.simple_tag()
def snacksales_home_url() -> str:
    """Return the SnackSales home URL.

    ``accounts:dashboard`` is role-aware (DashboardView branches on
    ``can_access_admin_dashboard``), so both Administrators and Vendors
    land on the correct page via this single URL.
    """
    return reverse("accounts:dashboard")
