"""Shared role fixture for the audit app tests.

One non-superuser Administrator in the ``Administrador`` group is reused
verbatim by the shell-placement and navigation assertions: only the group
role reaches the categorized sidebar, which is where the "Auditoría" item
lives. The gate assertions build exact permission sets on the fly with
``http_auth._admin_with``. This is the sanctioned use of a ``conftest.py``
fixture - a genuinely shared, unmodified object - per AGENTS.md section 11.
Never add a fixture named ``client`` here: it would shadow ``pytest-django``'s
HTTP test client.
"""

from typing import cast

import pytest

from apps.accounts.models import User
from apps.accounts.tests.factories import AdministratorFactory


@pytest.fixture
def administrador() -> User:
    """A non-superuser Administrator member of the ``Administrador`` group."""
    return cast(User, AdministratorFactory())
