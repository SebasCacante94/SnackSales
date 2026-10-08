"""Tests for the ``sales.export`` catalog permission (ADR 0011).

Extracting the business's sales history out of the system is a capability
distinct from reading a Sale on screen, so it gets its own catalog codename
(ADR 0011). This module pins that decision where it can be violated:

- the codename exists, in catalog order, with its Spanish name;
- ``Administrador`` holds it by rule and ``Usuario general`` does not, both
  verified explicitly instead of assumed from the "grants everything" rule;
- the data migration that materializes it is idempotent and bidirectionally
  reconciles the declared role Groups (the new ``sync_permission_catalog``
  contract) - no schema operation and no unrelated row deletion.
"""

from __future__ import annotations

import re
from importlib import import_module
from typing import Any, cast

import pytest
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.db.migrations.operations.special import RunPython
from django.test import Client
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.permissions import (
    ADMINISTRATOR_GROUP_NAME,
    CATALOG_CODENAMES,
    DEFAULT_GROUP_NAME,
    GROUP_PERMISSIONS,
    PERMISSION_CATALOG,
    get_effective_permissions,
    has_permission,
    sync_permission_catalog,
)
from apps.accounts.tests.factories import AdminFactory, UserFactory, VendorFactory
from apps.sales.models import Sale

EXPORT_CODENAME = "sales.export"

migration_module = cast(
    Any, import_module("apps.accounts.migrations.0005_seed_sales_export_permission")
)


def _run_export_seed() -> None:
    """Invoke the 0005 data migration with test-friendly arguments."""
    migration_module.seed_sales_export_permission(cast(Any, None), cast(Any, None))


def _group(name: str) -> Group:
    """Return the seeded role Group by name."""
    return Group.objects.get(name=name)


def _row_for(markup: str, codename: str) -> str:
    """Return the permission table row rendering ``codename``.

    The screen renders one row per catalog entry, so the row is sliced out to
    scope source/effective assertions to *this* permission instead of
    matching anywhere in the page.
    """
    rows = re.finditer(r"<tr[^>]*>.*?</tr>", markup, re.DOTALL)
    for match in rows:
        if f'value="{codename}"' in match.group():
            return match.group()
    raise AssertionError(f"no row renders {codename}")


@pytest.fixture(autouse=True)
def _seeded_catalog() -> None:
    """Ensure the catalog and role Groups exist before every test."""
    sync_permission_catalog()


@pytest.mark.django_db
class TestSalesExportIsInTheCatalog:
    """The codename exists and sits in the ``sales`` block, in catalog order."""

    def test_catalog_should_declare_sales_export_with_its_spanish_name(self) -> None:
        """``sales.export`` is declared once, named for the screen that shows it."""
        entries = dict(PERMISSION_CATALOG)
        assert entries[EXPORT_CODENAME] == "Exportar ventas"

    def test_catalog_should_place_it_inside_the_sales_block(self) -> None:
        """It follows the other ``sales`` verbs rather than trailing the catalog."""
        codenames = [codename for codename, _name in PERMISSION_CATALOG]
        assert [
            codename for codename in codenames if codename.startswith("sales.")
        ] == [
            "sales.create",
            "sales.view_own",
            "sales.update_own",
            "sales.cancel_own",
            "sales.view_all",
            "sales.update_all",
            "sales.cancel_all",
            EXPORT_CODENAME,
        ]

    def test_catalog_codenames_should_recognize_it(self) -> None:
        """``CATALOG_CODENAMES`` and ``has_permission`` accept the new codename."""
        assert EXPORT_CODENAME in CATALOG_CODENAMES
        assert has_permission(AdminFactory(), EXPORT_CODENAME)

    def test_permission_row_should_be_anchored_to_the_sale_model(self) -> None:
        """The row resolves against ``sales.Sale``; no new model is introduced.

        The catalog prefix already mapped to ``sales.Sale``, so the codename
        needs no new ``ContentType`` anchor.
        """
        permission = Permission.objects.get(codename=EXPORT_CODENAME)
        assert permission.content_type == ContentType.objects.get_for_model(Sale)


@pytest.mark.django_db
class TestSalesExportGroupMembership:
    """``Administrador`` receives it; ``Usuario general`` does not."""

    def test_administrator_should_hold_it_by_rule(self) -> None:
        """The group grant is verified, not inferred from "grants the catalog"."""
        granted = _group(ADMINISTRATOR_GROUP_NAME).permissions.values_list(
            "codename", flat=True
        )
        assert EXPORT_CODENAME in granted

    def test_administrator_member_should_hold_it_effectively(self) -> None:
        """A non-superuser Administrator is the export's real user."""
        user = cast(User, UserFactory(is_superuser=False))
        user.groups.add(_group(ADMINISTRATOR_GROUP_NAME))
        assert has_permission(user, EXPORT_CODENAME)

    def test_usuario_general_should_not_hold_it(self) -> None:
        """A Vendor may read sales; extracting them is not theirs to do."""
        assert EXPORT_CODENAME not in GROUP_PERMISSIONS[DEFAULT_GROUP_NAME]
        granted = _group(DEFAULT_GROUP_NAME).permissions.values_list(
            "codename", flat=True
        )
        assert EXPORT_CODENAME not in granted

    def test_vendor_member_should_not_hold_it_effectively(self) -> None:
        """The base-group Vendor holds every sales verb except the export."""
        vendor = cast(User, VendorFactory())
        effective = get_effective_permissions(vendor)
        assert EXPORT_CODENAME not in effective
        assert "sales.view_own" in effective


@pytest.mark.django_db
class TestSalesExportSeedMigration:
    """The 0005 data migration: idempotent, additive, schema-free."""

    def test_seed_should_create_the_permission_row(self) -> None:
        """The seed materializes the codename as a real ``Permission``."""
        Permission.objects.filter(codename=EXPORT_CODENAME).delete()
        _run_export_seed()
        assert Permission.objects.filter(codename=EXPORT_CODENAME).exists()

    def test_seed_should_be_idempotent(self) -> None:
        """Re-running duplicates neither the permission nor the grant."""

        def _snapshot() -> tuple[int, int, int]:
            return (
                Permission.objects.filter(codename__in=CATALOG_CODENAMES).count(),
                _group(ADMINISTRATOR_GROUP_NAME).permissions.count(),
                _group(DEFAULT_GROUP_NAME).permissions.count(),
            )

        _run_export_seed()
        before = _snapshot()
        _run_export_seed()
        assert _snapshot() == before

    def test_seed_should_remove_a_stray_manual_grant_from_a_declared_group(
        self,
    ) -> None:
        """Group grants reconcile bidirectionally, never accumulating.

        ``sync_permission_catalog`` removes a codename that a declared
        Group holds outside its composition, so the two role Groups stay
        exactly ``GROUP_PERMISSIONS`` after a reseed. Overrides and direct
        grants live on different surfaces and are never touched - only the
        stale group row is dropped, the ``Permission`` row itself survives.
        """
        group = _group(ADMINISTRATOR_GROUP_NAME)
        manual = Permission.objects.create(
            codename="custom.manual",
            name="Permiso manual",
            content_type=ContentType.objects.get_for_model(User),
        )
        group.permissions.add(manual)
        _run_export_seed()
        assert not group.permissions.filter(codename="custom.manual").exists()
        assert Permission.objects.filter(codename="custom.manual").exists()

    def test_migration_should_run_no_schema_operation(self) -> None:
        """It declares only ``RunPython``, so no table or column is created.

        The catalog is materialized into Django's own ``auth_permission``
        table; inventing a schema for one codename is exactly what this
        migration must not do.
        """
        operations = migration_module.Migration.operations
        assert operations
        assert all(isinstance(operation, RunPython) for operation in operations)


@pytest.mark.django_db
class TestSalesExportOnThePermissionScreen:
    """``accounts:user_permissions`` lists it with no changes of its own.

    The screen iterates the catalog, so a new codename must appear by
    itself; if it did not, the screen would be hiding a permission the
    business can grant - which is how a capability silently becomes
    unreachable.
    """

    def _screen(self, target: User) -> str:
        """Render the permission screen for ``target`` as an Administrator."""
        administrator = cast(User, UserFactory(is_superuser=False))
        administrator.groups.add(_group(ADMINISTRATOR_GROUP_NAME))
        http_client = Client()
        http_client.force_login(administrator)
        response = http_client.get(
            reverse("accounts:user_permissions", args=[str(target.pk)])
        )
        assert response.status_code == 200
        return response.content.decode()

    def test_screen_should_list_it_with_its_spanish_name(self) -> None:
        """It renders as a row in the Ventas section."""
        content = self._screen(UserFactory())
        assert "Exportar ventas" in content
        assert '<input type="hidden" name="permission" value="sales.export">' in content

    def test_screen_should_show_the_group_source_for_an_administrator(self) -> None:
        """A group-granted target shows the group as its source."""
        target = cast(User, UserFactory())
        target.groups.add(_group(ADMINISTRATOR_GROUP_NAME))
        content = self._screen(target)
        row = _row_for(content, EXPORT_CODENAME)
        assert "Grupo: Administrador" in row
        assert "Efectivo" in row

    def test_screen_should_show_unassigned_for_a_vendor(self) -> None:
        """A Vendor target shows it as unassigned, so the grant is visible."""
        content = self._screen(VendorFactory())
        row = _row_for(content, EXPORT_CODENAME)
        assert "Sin asignar" in row
        assert "Inactivo" in row
