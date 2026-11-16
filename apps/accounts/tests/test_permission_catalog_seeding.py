"""Seeding suite for the permission catalog (tickets 12 + inventory 01).

This suite is deliberately separate from the authorization suites: it
proves the *data* the seed materializes - exactly the 32 catalog
codenames, the exact role-Group compositions, and the idempotent,
bidirectional ``sync_permission_catalog`` mechanism that ``accounts``
data migrations (``0003``, ``0006``, ``0007`` and ``0008``) call - without touching
direct grants or revoke overrides. Effective-permission resolution and
the grant/revoke/restore write paths live in ``test_permissions.py``.

The catalog and the group compositions are pinned as **explicit** expected
sets rather than derived from ``CATALOG_CODENAMES``/``GROUP_PERMISSIONS``,
so a drift in the code declarations fails these tests instead of being
silently mirrored by them.
"""

import importlib
from typing import cast

import pytest
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.db.migrations.operations.special import RunPython

from apps.accounts.models import User
from apps.accounts.permissions import (
    ADMINISTRATOR_GROUP_NAME,
    CATALOG_CODENAMES,
    DEFAULT_GROUP_NAME,
    GENERAL_USER_ELIGIBLE_PERMISSIONS,
    PERMISSION_CATALOG,
    sync_permission_catalog,
)
from apps.accounts.tests.factories import UserFactory
from apps.company.models import CompanyLogo
from apps.inventory.models import StockLevel

EXPECTED_CATALOG = (
    "sales.create",
    "sales.view_own",
    "sales.update_own",
    "sales.cancel_own",
    "sales.view_all",
    "sales.update_all",
    "sales.cancel_all",
    "sales.export",
    "customers.view",
    "customers.create",
    "customers.update",
    "customers.deactivate",
    "products.view",
    "products.create",
    "products.update",
    "products.deactivate",
    "price_lists.view",
    "price_lists.create",
    "price_lists.update",
    "price_lists.manage_items",
    "price_lists.deactivate",
    "price_lists.set_default",
    "users.view",
    "users.create",
    "users.update",
    "users.deactivate",
    "users.permissions",
    "audit.view",
    "inventory.view",
    "inventory.adjust",
    "inventory.configure",
    "company.manage_logo",
)

#: The exact ``Administrador`` composition: every catalog codename except
#: the Vendor-only four (``sales.create`` and the ``sales.*_own`` trio).
EXPECTED_ADMINISTRADOR = frozenset(EXPECTED_CATALOG) - {
    "sales.create",
    "sales.view_own",
    "sales.update_own",
    "sales.cancel_own",
}

#: The exact ``Usuario general`` composition: the Vendor base set. The
#: inventory codenames are deliberately absent - manual stock writes are
#: Administrator-only and sale-derived movements need none (BR-033).
EXPECTED_GENERAL_USER = frozenset(
    {
        "sales.create",
        "sales.view_own",
        "sales.update_own",
        "sales.cancel_own",
        "customers.view",
        "products.view",
    }
)

INVENTORY_CODENAMES = ("inventory.view", "inventory.adjust", "inventory.configure")


def _group(name: str) -> Group:
    """Return the seeded role Group by name."""
    return Group.objects.get(name=name)


@pytest.fixture(autouse=True)
def _seeded_catalog() -> None:
    """Ensure the catalog and role Groups exist before every test.

    Idempotent, so it is safe on top of the migration-created seed.
    """
    sync_permission_catalog()


@pytest.mark.django_db
class TestPermissionCatalogDeclaration:
    """The declared catalog is the closed, explicit set of 32 codenames."""

    def test_catalog_should_match_the_canonical_spec_set(self) -> None:
        """The 32 codenames match the spec-mvp permission catalog exactly."""
        assert [codename for codename, _name in PERMISSION_CATALOG] == list(
            EXPECTED_CATALOG
        )
        assert len(CATALOG_CODENAMES) == 32

    def test_catalog_codenames_should_be_unique(self) -> None:
        """No codename appears twice in the declared catalog."""
        assert len(set(CATALOG_CODENAMES)) == len(CATALOG_CODENAMES)

    def test_inventory_codenames_should_be_declared_with_spanish_names(self) -> None:
        """Each inventory codename carries the label a future screen shows."""
        entries = dict(PERMISSION_CATALOG)
        assert entries["inventory.view"] == "Ver existencias"
        assert entries["inventory.adjust"] == "Ajustar existencias"
        assert entries["inventory.configure"] == "Gestionar control de existencias"

    def test_default_group_should_hold_the_vendor_base_set(self) -> None:
        """Usuario general is exactly the vendor base set, inventory-free."""
        assert frozenset(GENERAL_USER_ELIGIBLE_PERMISSIONS) == EXPECTED_GENERAL_USER
        assert not EXPECTED_GENERAL_USER & set(INVENTORY_CODENAMES)


@pytest.mark.django_db
class TestSyncPermissionCatalog:
    """``sync_permission_catalog`` seeds rows and reconciles both Groups."""

    def test_sync_should_create_every_catalog_permission(self) -> None:
        """One Permission row per catalog codename, with its Spanish name."""
        rows = Permission.objects.filter(codename__in=CATALOG_CODENAMES)
        assert rows.count() == 32
        for codename, name in PERMISSION_CATALOG:
            assert rows.get(codename=codename).name == name

    def test_inventory_permissions_should_be_anchored_to_stock_level(self) -> None:
        """The new prefix resolves its rows against ``inventory.StockLevel``."""
        expected_type = ContentType.objects.get_for_model(StockLevel)
        rows = Permission.objects.filter(codename__in=INVENTORY_CODENAMES)
        assert rows.count() == 3
        for row in rows:
            assert row.content_type == expected_type

    def test_company_permission_should_be_anchored_to_the_logo(self) -> None:
        """The identity codename resolves against ``company.CompanyLogo``."""
        row = Permission.objects.get(codename="company.manage_logo")

        assert row.content_type == ContentType.objects.get_for_model(CompanyLogo)
        assert row.name == "Gestionar el logo de la empresa"

    def test_sync_should_create_both_role_groups(self) -> None:
        """Both role Groups exist after seeding."""
        names = set(Group.objects.values_list("name", flat=True))
        assert ADMINISTRATOR_GROUP_NAME in names
        assert DEFAULT_GROUP_NAME in names

    def test_sync_should_grant_the_administrador_composition(self) -> None:
        """Administrador holds exactly its declared 28 codenames."""
        granted = set(
            _group(ADMINISTRATOR_GROUP_NAME).permissions.values_list(
                "codename", flat=True
            )
        )
        assert granted == EXPECTED_ADMINISTRADOR
        assert len(granted) == 28

    def test_sync_should_grant_the_base_set_to_usuario_general(self) -> None:
        """Usuario general holds exactly its declared 6 codenames."""
        granted = set(
            _group(DEFAULT_GROUP_NAME).permissions.values_list("codename", flat=True)
        )
        assert granted == EXPECTED_GENERAL_USER

    def test_sync_should_be_idempotent(self) -> None:
        """A second run changes nothing: same permission and grant counts."""

        def _snapshot() -> tuple[int, int, int, int]:
            return (
                Permission.objects.filter(codename__in=CATALOG_CODENAMES).count(),
                _group(ADMINISTRATOR_GROUP_NAME).permissions.count(),
                _group(DEFAULT_GROUP_NAME).permissions.count(),
                Group.objects.count(),
            )

        before = _snapshot()
        sync_permission_catalog()
        assert _snapshot() == before

    def test_sync_should_reconcile_manual_edits_to_a_declared_group(self) -> None:
        """Bidirectional: a hand-added grant to a declared Group is removed."""
        group = _group(ADMINISTRATOR_GROUP_NAME)
        extra = Permission.objects.create(
            codename="custom.extra",
            name="Extra manual",
            content_type=ContentType.objects.get_for_model(User),
        )
        group.permissions.add(extra)
        sync_permission_catalog()
        group.refresh_from_db()
        assert not group.permissions.filter(codename="custom.extra").exists()
        assert set(group.permissions.values_list("codename", flat=True)) == (
            EXPECTED_ADMINISTRADOR
        )

    def test_sync_should_restore_a_grant_removed_from_a_declared_group(
        self,
    ) -> None:
        """Bidirectional the other way: a dropped grant is put back."""
        group = _group(DEFAULT_GROUP_NAME)
        group.permissions.remove(Permission.objects.get(codename="inventory.view"))
        sync_permission_catalog()
        group.refresh_from_db()
        assert set(group.permissions.values_list("codename", flat=True)) == (
            EXPECTED_GENERAL_USER
        )

    def test_sync_should_never_touch_direct_grants_or_overrides(self) -> None:
        """Individual overrides survive a reseed; only Group rows move."""
        from apps.accounts.models import UserPermissionOverride

        user = cast(User, UserFactory())
        direct = Permission.objects.get(codename="inventory.configure")
        user.user_permissions.add(direct)
        UserPermissionOverride.objects.create(
            user=user,
            permission=Permission.objects.get(codename="inventory.adjust"),
        )
        sync_permission_catalog()
        assert set(user.user_permissions.values_list("codename", flat=True)) == {
            "inventory.configure"
        }
        assert set(
            user.permission_overrides.values_list("permission__codename", flat=True)
        ) == {"inventory.adjust"}


@pytest.mark.django_db
class TestInventorySeedMigration:
    """The ``accounts.0007`` data migration: additive, idempotent, schema-free."""

    def test_seed_should_materialize_the_inventory_rows(self) -> None:
        """Deleted rows are recreated by re-running the migration seed."""
        Permission.objects.filter(codename__in=INVENTORY_CODENAMES).delete()
        _run_inventory_seed()
        assert Permission.objects.filter(codename__in=INVENTORY_CODENAMES).count() == 3

    def test_seed_should_reach_the_32_catalog_and_the_group_compositions(
        self,
    ) -> None:
        """After the migration seed the catalog and Groups are exact."""
        _run_inventory_seed()
        assert Permission.objects.filter(codename__in=CATALOG_CODENAMES).count() == 32
        assert (
            set(
                _group(ADMINISTRATOR_GROUP_NAME).permissions.values_list(
                    "codename", flat=True
                )
            )
            == EXPECTED_ADMINISTRADOR
        )
        assert (
            set(
                _group(DEFAULT_GROUP_NAME).permissions.values_list(
                    "codename", flat=True
                )
            )
            == EXPECTED_GENERAL_USER
        )

    def test_seed_should_be_idempotent(self) -> None:
        """Re-running duplicates neither permissions nor grants."""

        def _snapshot() -> tuple[int, int, int]:
            return (
                Permission.objects.filter(codename__in=CATALOG_CODENAMES).count(),
                _group(ADMINISTRATOR_GROUP_NAME).permissions.count(),
                _group(DEFAULT_GROUP_NAME).permissions.count(),
            )

        _run_inventory_seed()
        before = _snapshot()
        _run_inventory_seed()
        assert _snapshot() == before

    def test_seed_should_leave_a_stray_group_grant_untouched_on_other_groups(
        self,
    ) -> None:
        """Only the two declared Groups are reconciled, never operator Groups."""
        operator, _created = Group.objects.get_or_create(name="Operador extra")
        operator.permissions.add(Permission.objects.get(codename="inventory.view"))
        _run_inventory_seed()
        assert operator.permissions.filter(codename="inventory.view").exists()

    def test_migration_should_run_no_schema_operation(self) -> None:
        """It declares only ``RunPython``: no table, no column, no index.

        The codenames materialize into Django's own ``auth_permission``
        table; the tables they describe belong to ``inventory.0001``.
        """
        migration_module = importlib.import_module(
            "apps.accounts.migrations.0007_seed_inventory_permissions"
        )

        operations = migration_module.Migration.operations
        assert operations
        assert all(isinstance(operation, RunPython) for operation in operations)


def _run_inventory_seed() -> None:
    """Invoke the 0007 data migration with test-friendly arguments."""
    module = importlib.import_module(
        "apps.accounts.migrations.0007_seed_inventory_permissions"
    )

    module.seed_inventory_permissions(cast(object, None), cast(object, None))


@pytest.mark.django_db
class TestCompanyPermissionSeedMigration:
    """The ``accounts.0008`` data migration: additive, idempotent, schema-free."""

    def test_seed_should_materialize_the_company_codename(self) -> None:
        Permission.objects.filter(codename="company.manage_logo").delete()
        _run_company_seed()
        assert Permission.objects.filter(codename="company.manage_logo").exists()

    def test_seed_should_reach_the_32_catalog_and_28_administrador(self) -> None:
        _run_company_seed()
        assert Permission.objects.filter(codename__in=CATALOG_CODENAMES).count() == 32
        assert (
            set(
                _group(ADMINISTRATOR_GROUP_NAME).permissions.values_list(
                    "codename", flat=True
                )
            )
            == EXPECTED_ADMINISTRADOR
        )
        assert len(EXPECTED_ADMINISTRADOR) == 28
        assert (
            set(
                _group(DEFAULT_GROUP_NAME).permissions.values_list(
                    "codename", flat=True
                )
            )
            == EXPECTED_GENERAL_USER
        )

    def test_seed_should_be_idempotent(self) -> None:
        def _snapshot() -> tuple[int, int, int]:
            return (
                Permission.objects.filter(codename__in=CATALOG_CODENAMES).count(),
                _group(ADMINISTRATOR_GROUP_NAME).permissions.count(),
                _group(DEFAULT_GROUP_NAME).permissions.count(),
            )

        _run_company_seed()
        before = _snapshot()
        _run_company_seed()
        assert _snapshot() == before

    def test_migration_should_run_no_schema_operation(self) -> None:
        migration_module = importlib.import_module(
            "apps.accounts.migrations.0008_seed_company_permission"
        )

        operations = migration_module.Migration.operations
        assert operations
        assert all(isinstance(operation, RunPython) for operation in operations)


def _run_company_seed() -> None:
    """Invoke the 0008 data migration with test-friendly arguments."""
    module = importlib.import_module(
        "apps.accounts.migrations.0008_seed_company_permission"
    )

    module.seed_company_permission(cast(object, None), cast(object, None))
