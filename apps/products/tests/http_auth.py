"""HTTP-seam authentication helpers for the products admin tests.

The Administrator product-management screens (ADR 0008) are exercised over
the HTTP seam with a non-superuser Administrator holding an exact set of
catalog codenames and an authenticated test client. These two builders are
shared by every products admin view test module (list, create, detail,
update, status toggle), so a single definition here prevents the copy-pasted
``_make_admin()``/``_login()`` helpers that AGENTS.md section 11 rejects.
They are parameterized creators, not verbatim shared fixtures, so they live
in a plain helper module - not ``conftest.py``, which is reserved for
genuinely-shared unmodified objects (see ``apps/accounts/tests/conftest.py``).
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
