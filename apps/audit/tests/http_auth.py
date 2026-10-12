"""HTTP-seam helpers for the audit admin tests.

The read-only "Auditoría" screen (ADR 0012) is exercised over the HTTP seam
with a non-superuser Administrator holding an exact set of catalog codenames
and an authenticated test client. These builders are shared by every audit
view test module, so a single definition here prevents the copy-pasted
``_make_admin()``/``_login()``/``_get()`` helpers that AGENTS.md section 11
rejects. They mirror ``apps/pricing/tests/http_auth.py`` on purpose: the
helpers are per-app (the same rule that keeps ``factories.py`` per-app), and
sharing a root-level test helper module across apps would couple apps that do
not depend on each other.
"""

from typing import Any, cast

from django.contrib.auth.models import Permission
from django.test import Client
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import AdminFactory

PASSWORD = "password123"


def _admin_with(*codenames: str) -> User:
    """Return a non-superuser Administrator holding exactly ``codenames``."""
    admin = cast(User, AdminFactory(is_superuser=False))
    admin.user_permissions.add(*Permission.objects.filter(codename__in=codenames))
    return admin


def _login(user: User) -> Client:
    """Return an authenticated HTTP test client for ``user``."""
    http = Client()
    assert http.login(email=user.email, password=PASSWORD)
    return http


def audit_list_html(user: User, params: dict[str, str] | None = None) -> str:
    """Return the rendered "Auditoría" body for ``user`` with ``params``.

    Both the date-range (Ticket 02) and filters (Ticket 03) suites GET the
    same screen, so the seam lives here rather than being re-written in each
    module.
    """
    return _login(user).get(reverse("audit:list"), params).content.decode()


def audit_list_response(
    user: User,
    params: dict[str, str] | None = None,
    *,
    htmx: bool = False,
) -> Any:
    """Return the raw ``audit:list`` response for ``user`` with ``params``.

    Unlike :func:`audit_list_html`, this keeps the whole response so a test can
    read the status code and headers. The HTMX-parity suite (Ticket 07) needs
    exactly that to assert the fragment target and the ``HX-Retarget`` on a
    rejected form, so ``htmx`` sends the request header the view reads for
    :func:`apps.audit.views._is_htmx`. The return is ``Any`` because
    ``django-stubs`` types the test client's response as a private class that is
    not exported for callers to name.
    """
    headers = {"HTTP_HX_REQUEST": "true"} if htmx else {}
    return _login(user).get(reverse("audit:list"), params, **headers)
