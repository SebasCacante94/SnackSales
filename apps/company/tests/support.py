"""Typed role helpers shared by the company identity suites.

Factory-boy factories are typed as returning the factory class rather than the
domain model, so a test that passes one where a ``User`` belongs needs one
cast. Keeping that cast here avoids the three verbatim ``_admin()`` wrappers
the first version of these suites carried, which is the duplication AGENTS.md
section 11 rejects.
"""

from __future__ import annotations

from typing import cast

from apps.accounts.models import User
from apps.accounts.tests.factories import AdministratorFactory, VendorFactory


def administrator() -> User:
    """Return a non-superuser Administrator holding the catalog baseline."""
    return cast(User, AdministratorFactory())


def vendor() -> User:
    """Return a Vendor holding the ``Usuario general`` base set."""
    return cast(User, VendorFactory())
