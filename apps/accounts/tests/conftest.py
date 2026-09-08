"""Shared role fixtures for the accounts app tests.

Two roles are reused verbatim across the navigation and dashboard test
modules: a base Vendor in the ``Usuario general`` group and a non-superuser
Administrator in the ``Administrador`` group. They are genuinely shared,
unmodified objects, which is the sanctioned use of ``conftest.py`` fixtures
(AGENTS.md, Testing); test-specific state stays at the call site. Never add
a fixture named ``client`` here - it would shadow Django's test client.
"""

from typing import cast

import pytest
from django.contrib.auth.models import Group

from apps.accounts.models import User
from apps.accounts.permissions import ADMINISTRATOR_GROUP_NAME, DEFAULT_GROUP_NAME
from apps.accounts.tests.factories import AdminFactory, VendorFactory


@pytest.fixture
def usuario_general() -> User:
    """A Vendor member of the ``Usuario general`` group."""
    vendor = cast(User, VendorFactory())
    vendor.groups.add(Group.objects.get(name=DEFAULT_GROUP_NAME))
    return vendor


@pytest.fixture
def administrador() -> User:
    """A non-superuser Administrator member of the ``Administrador`` group."""
    admin = cast(User, AdminFactory(is_superuser=False))
    admin.groups.add(Group.objects.get(name=ADMINISTRATOR_GROUP_NAME))
    return admin
