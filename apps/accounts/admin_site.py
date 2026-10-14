"""The superuser-only Django Admin site (ADR 0014).

Django Admin is an operational console reserved for the technical superuser,
not a business surface. Access requires ``is_active`` **and** ``is_superuser``;
``is_staff`` alone is not sufficient. This module provides the two overrides
that encode that boundary:

- :meth:`SnackSalesAdminSite.has_permission` bounces any non-superuser from
  every internal Admin page (``admin_view``), so a staff non-superuser cannot
  open the console even by typing its URL.
- :meth:`SnackSalesAdminAuthenticationForm.confirm_login_allowed` rejects a
  non-superuser explicitly at the Admin login, because Django's stock form
  only checks ``is_staff`` and would otherwise let a staff non-superuser
  authenticate and then loop.

Both hooks are required and both are tested (the form and direct page
access). The form deliberately does not require ``is_staff``: the boundary
keys on ``is_superuser`` and ``is_staff`` is aligned to it, so the form's rule
matches :meth:`SnackSalesAdminSite.has_permission` exactly.

The site is installed through :class:`config.admin.SnackSalesAdminConfig`
(``AdminConfig.default_site``), keeping the site name and the ``admin``
namespace unchanged so existing URLs and registrations are untouched.
"""

from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.admin.sites import AdminSite
from django.contrib.auth.forms import AuthenticationForm
from django.core.exceptions import ValidationError
from django.http import HttpRequest

from apps.accounts.models import User


class SnackSalesAdminAuthenticationForm(AdminAuthenticationForm):
    """Admin login form that admits only active superusers.

    Django's ``AdminAuthenticationForm`` only rejects accounts without
    ``is_staff``; a staff non-superuser would authenticate. This override
    re-anchors the check on ``is_superuser`` so the form enforces the same
    rule as :meth:`SnackSalesAdminSite.has_permission`.
    """

    def confirm_login_allowed(self, user: User) -> None:
        """Reject any account that is not an active superuser.

        The active-account rule comes from the base form (``is_active``); the
        superuser rule is added here. ``is_staff`` is intentionally not
        required, because the boundary keys on ``is_superuser`` alone.
        """
        AuthenticationForm.confirm_login_allowed(self, user)
        if not user.is_superuser:
            raise ValidationError(
                self.error_messages["invalid_login"],
                code="invalid_login",
                params={"username": self.username_field.verbose_name},
            )


class SnackSalesAdminSite(AdminSite):
    """Admin site whose every page requires an active superuser.

    ``is_staff`` is deliberately ignored: it is a Django flag, not the
    business/technical distinction, so it is never the gate.
    """

    login_form = SnackSalesAdminAuthenticationForm

    #: Suppress Django's built-in "View site" link. It targets ``site_url``,
    #: which defaults to ``/`` - the business site root the superuser is
    #: denied by the business-route boundary. The Admin is a separate plane,
    #: so no visible Admin link may point into the business shell (ADR 0014).
    site_url: str | None = None

    def has_permission(self, request: HttpRequest) -> bool:
        """Allow only an active superuser; ``is_staff`` is not sufficient."""
        user = request.user
        return bool(user.is_active and user.is_superuser)
