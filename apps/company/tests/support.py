"""Typed role and stored-logo helpers shared by the company identity suites.

Factory-boy factories are typed as returning the factory class rather than the
domain model, so a test that passes one where a ``User`` belongs needs one
cast. Keeping that cast here avoids the three verbatim ``_admin()`` wrappers
the first version of these suites carried, which is the duplication AGENTS.md
section 11 rejects. The same rule applies to the one-logo setup every suite
needs: it is written once here instead of copied as a local ``_stored_logo``.
"""

from __future__ import annotations

from typing import cast

from apps.accounts.models import User
from apps.accounts.tests.factories import AdministratorFactory, VendorFactory
from apps.company.models import CompanyLogo
from apps.company.services import set_company_logo
from apps.company.shapes import LogoShape
from apps.company.tests.images import logo_upload


def administrator() -> User:
    """Return a non-superuser Administrator holding the catalog baseline."""
    return cast(User, AdministratorFactory())


def vendor() -> User:
    """Return a Vendor holding the ``Usuario general`` base set."""
    return cast(User, VendorFactory())


def stored_logo(*, shape: LogoShape = "circle") -> CompanyLogo:
    """Store one valid logo and return the refreshed singleton."""
    logo = set_company_logo(
        actor=administrator(),
        image=logo_upload(size=1024),
        shape=shape,
    )
    logo.refresh_from_db()
    return logo
