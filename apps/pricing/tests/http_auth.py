"""HTTP-seam authentication helpers for the pricing admin tests.

The Administrator price-list management screens (ADR 0009) are exercised over
the HTTP seam with a non-superuser Administrator holding an exact set of
catalog codenames and an authenticated test client. These two builders are
shared by every pricing admin view test module, so a single definition here
prevents the copy-pasted ``_make_admin()``/``_login()`` helpers that
AGENTS.md section 11 rejects. They are parameterized creators, not verbatim
shared fixtures, so they live in a plain helper module - not ``conftest.py``,
which is reserved for genuinely-shared unmodified objects (see
``apps/accounts/tests/conftest.py``). They mirror
``apps/products/tests/http_auth.py`` on purpose: the helpers are per-app (the
same rule that keeps ``factories.py`` per-app), and sharing a root-level test
helper module across apps would couple apps that do not depend on each other.
"""

from typing import cast

from django.contrib.auth.models import Permission
from django.test import Client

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
