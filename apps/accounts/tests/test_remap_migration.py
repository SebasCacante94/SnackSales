"""Tests for the 0006 account catalog remap data migration.

``0006_remap_permission_catalog`` reshapes a database that still holds the
old 23-codename catalog (pre-scope-split, pre-soft-action-renames) into the
28-codename catalog. Environments that can hold legacy state:

- ``Permission`` rows for ``sales.view/update/cancel`` and
  ``customers.delete`` / ``products.delete`` / ``price_lists.delete``;
- the two declared role ``Group`` objects still granting the legacy sales
  trio (older than the current composition) or the legacy ``*_delete``
  codenames;
- operator-created ``Group`` objects with a legacy codename (the seed never
  reconciles those);
- direct ``user_permissions`` grants and ``UserPermissionOverride`` revokes
  referencing a legacy codename (the seed never touches individual choices).

These tests drive the real ``MigrationExecutor`` against the PostgreSQL test
database (like ``apps/pricing/tests/test_migrations.py``), so they exercise
``apps.get_model`` historical-model resolution, group-affinity successor
choice, the safe-prune guard, and idempotency on a freshly seeded database.
"""

from importlib import import_module
from typing import Any, cast

import pytest
from django.contrib.auth.models import Group, Permission
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from apps.accounts.models import User
from apps.accounts.permission_catalog import (
    ADMINISTRATOR_GROUP_NAME,
    CATALOG_CODENAMES,
    CATALOG_MODEL_LABELS,
    DEFAULT_GROUP_NAME,
    GROUP_PERMISSIONS,
)
from apps.accounts.permissions import sync_permission_catalog

ACCOUNTS_BEFORE_0006 = ("accounts", "0005_seed_sales_export_permission")
ACCOUNTS_0006 = ("accounts", "0006_remap_permission_catalog")

#: The other apps the remap migration's historical view needs, at their
#: first migration. A project state built for ``ACCOUNTS_BEFORE_0006`` alone
#: contains no models for these apps (their migrations are not in that
#: node's plan), so the test's historical setup requests their leaves
#: explicitly - the app set ``0006`` declares as dependencies, plus
#: ``inventory`` and ``company``: the seed helper walks the live
#: ``CATALOG_MODEL_LABELS`` prefix map to build content types, and that map now
#: anchors the ``inventory.*`` codenames to ``inventory.StockLevel`` and
#: ``company.manage_logo`` to ``company.CompanyLogo``.
DEPENDENCY_APP_LEAVES = [
    ("customers", "0001_initial"),
    ("products", "0001_initial"),
    ("pricing", "0001_initial"),
    ("sales", "0001_initial"),
    ("audit", "0001_initial"),
    ("inventory", "0001_initial"),
    ("company", "0001_initial"),
]

migration_module = cast(
    Any, import_module("apps.accounts.migrations.0006_remap_permission_catalog")
)

#: The 23-codename catalog as seeded before the scope split and renames.
OLD_CATALOG = [
    "sales.create",
    "sales.view",
    "sales.update",
    "sales.cancel",
    "sales.export",
    "customers.view",
    "customers.create",
    "customers.update",
    "customers.delete",
    "products.view",
    "products.create",
    "products.update",
    "products.delete",
    "price_lists.view",
    "price_lists.create",
    "price_lists.update",
    "price_lists.delete",
    "users.view",
    "users.create",
    "users.update",
    "users.deactivate",
    "users.permissions",
    "audit.view",
]

#: The legacy codenames the 0006 remap must replace and prune.
LEGACY_CODENAMES = {
    "sales.view",
    "sales.update",
    "sales.cancel",
    "customers.delete",
    "products.delete",
    "price_lists.delete",
}


def _migration_executor() -> MigrationExecutor:
    """Build a fresh MigrationExecutor against the test database."""
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    return executor


def _migrate(targets: list[tuple[str, str]]) -> None:
    """Migrate the test database to the given targets with a fresh executor.

    A new executor is built for every step so the loader re-reads the applied
    migrations from the database: reusing one executor would keep a stale
    ``applied_migrations`` view and treat a re-apply as a no-op.
    """
    _migration_executor().migrate(targets)


def _project_state(targets: list[tuple[str, str]]) -> Any:
    """Return the project state (historical models) for the given targets."""
    return _migration_executor().loader.project_state(targets)


def _historical(targets: list[tuple[str, str]]) -> Any:
    """Return the historical app registry for the given migration targets."""
    return _project_state(targets).apps


def _legacy_state_target() -> list[tuple[str, str]]:
    """Return the targets whose state mirrors what ``accounts.0006`` sees.

    The remap's own historical view at apply time includes every app it
    depends on, so a test that stands in for that state must request the same
    app set: the accounts leaf before ``0006`` plus the other apps' leaves.
    """
    return [ACCOUNTS_BEFORE_0006, *DEPENDENCY_APP_LEAVES]


def _seed_legacy_catalog(apps: Any) -> None:
    """Shrink the catalog back to its pre-0006 shape and legacy grants.

    Clears every ``Permission`` row and rebuilds the 23-codename catalog,
    restores the declared role Groups to their legacy compositions, adds an
    operator-created Group that holds a legacy codename (which the declared
    reconciliation must never touch), and seeds a grouping of individual
    choices: a direct grant on a role-less User and a revoke override on a
    ``Usuario general`` member.

    Args:
        apps: The historical app registry at ``ACCOUNTS_BEFORE_0006``.
    """
    permission_cls = apps.get_model("auth", "Permission")
    group_cls = apps.get_model("auth", "Group")
    content_type_cls = apps.get_model("contenttypes", "ContentType")
    user_cls = apps.get_model("accounts", "User")
    override_cls = apps.get_model("accounts", "UserPermissionOverride")

    permission_cls.objects.all().delete()
    group_cls.objects.all().delete()
    prefix_to_type: dict[str, Any] = {}
    for prefix, model_label in CATALOG_MODEL_LABELS.items():
        app_label, model = model_label.split(".", 1)
        prefix_to_type[prefix] = content_type_cls.objects.get_for_model(
            apps.get_model(app_label, model)
        )

    def make_permission(codename: str) -> Any:
        prefix = codename.split(".", 1)[0]
        return permission_cls(
            codename=codename, name=codename, content_type=prefix_to_type[prefix]
        )

    permission_cls.objects.bulk_create(
        make_permission(codename) for codename in OLD_CATALOG
    )

    admin = group_cls.objects.create(name=ADMINISTRATOR_GROUP_NAME)
    general = group_cls.objects.create(name=DEFAULT_GROUP_NAME)
    operator = group_cls.objects.create(name="Vendedor del municipio")
    admin.permissions.set(permission_cls.objects.all())
    general.permissions.set(
        permission_cls.objects.filter(
            codename__in={
                "sales.create",
                "sales.view",
                "sales.update",
                "sales.cancel",
                "customers.view",
                "products.view",
            }
        )
    )
    operator.permissions.set(permission_cls.objects.filter(codename="sales.view"))

    direct = user_cls(
        username="direct-grant",
        email="direct-grant@example.com",
        first_name="Otorgada",
        last_name="Directa",
    )
    direct.save()
    direct.user_permissions.add(
        *permission_cls.objects.filter(
            codename__in=["sales.cancel", "customers.delete"]
        )
    )

    revoked = user_cls(
        username="revoked",
        email="revoked@example.com",
        first_name="Revocada",
        last_name="Anulada",
    )
    revoked.save()
    revoked.groups.add(general)
    override_cls.objects.create(
        user=revoked,
        permission=permission_cls.objects.get(codename="sales.update"),
    )


def _restore_leaf() -> None:
    """Re-reach the migration leaf and reconcile the catalog.

    These ``transaction=True`` tests un-apply and re-apply ``accounts.0006``,
    which leaves the ``django_migrations`` bookkeeping mid-flight unless it is
    walked back to the leaf, and can leave the ``Permission`` tables in any
    shape (an aborted prune guard, for example). Reaching the leaf runs the
    remap forward one more time (repairing the leftover row) and the live
    catalog seed makes the final state exactly the current catalog composition
    the rest of the suite relies on.
    """
    _migrate(_migration_executor().loader.graph.leaf_nodes())
    sync_permission_catalog()


class TestRemapMigrationApply:
    """End-to-end apply of 0006 over a pre-0006 (legacy 23) database."""

    @pytest.mark.django_db(transaction=True)
    def test_0006_should_remap_groups_grants_overrides_and_prune(self) -> None:
        """A legacy catalog becomes the current catalog, capability-first."""
        target = [ACCOUNTS_BEFORE_0006]
        try:
            _migrate(target)
            _seed_legacy_catalog(_historical(_legacy_state_target()))
            _migrate([ACCOUNTS_0006])

            assert not Permission.objects.filter(codename__in=LEGACY_CODENAMES).exists()
            assert Permission.objects.filter(
                codename__in=CATALOG_CODENAMES
            ).count() == len(CATALOG_CODENAMES)

            admin = Group.objects.get(name=ADMINISTRATOR_GROUP_NAME)
            assert set(admin.permissions.values_list("codename", flat=True)) == set(
                GROUP_PERMISSIONS[ADMINISTRATOR_GROUP_NAME]
            )
            general = Group.objects.get(name=DEFAULT_GROUP_NAME)
            assert set(general.permissions.values_list("codename", flat=True)) == set(
                GROUP_PERMISSIONS[DEFAULT_GROUP_NAME]
            )

            operator = Group.objects.get(name="Vendedor del municipio")
            operator_codenames = set(
                operator.permissions.values_list("codename", flat=True)
            )
            assert {"sales.view_own", "sales.view_all"} <= operator_codenames

            direct = User.objects.get(email="direct-grant@example.com")
            direct_codenames = set(
                direct.user_permissions.values_list("codename", flat=True)
            )
            assert {
                "sales.cancel_own",
                "sales.cancel_all",
                "customers.deactivate",
            } <= direct_codenames
            assert not direct_codenames & LEGACY_CODENAMES

            revoked = User.objects.get(email="revoked@example.com")
            override_codenames = {
                override.permission.codename
                for override in revoked.permission_overrides.all()
            }
            assert override_codenames == {"sales.update_own", "sales.update_all"}
        finally:
            _restore_leaf()

    @pytest.mark.django_db(transaction=True)
    def test_0006_should_be_a_noop_on_a_freshly_seeded_database(self) -> None:
        """Re-running over a current catalog deletes nothing and reorders nothing."""
        try:
            _migrate([ACCOUNTS_BEFORE_0006])
            _migrate([ACCOUNTS_0006])

            assert not Permission.objects.filter(codename__in=LEGACY_CODENAMES).exists()
            assert Permission.objects.filter(
                codename__in=CATALOG_CODENAMES
            ).count() == len(CATALOG_CODENAMES)
            assert Group.objects.get(
                name=ADMINISTRATOR_GROUP_NAME
            ).permissions.count() == len(GROUP_PERMISSIONS[ADMINISTRATOR_GROUP_NAME])
        finally:
            _restore_leaf()


class TestSafePruneGuard:
    """The prune refuses to delete a row that still has a live reference."""

    @pytest.mark.django_db(transaction=True)
    def test_prune_should_raise_when_a_row_is_still_referenced(self) -> None:
        """A legacy row an override still targets cannot be deleted silently."""
        target = [ACCOUNTS_BEFORE_0006]
        try:
            _migrate(target)
            apps = _historical(_legacy_state_target())
            permission_cls = apps.get_model("auth", "Permission")
            content_type_cls = apps.get_model("contenttypes", "ContentType")
            user_cls = apps.get_model("accounts", "User")
            override_cls = apps.get_model("accounts", "UserPermissionOverride")

            permission_cls.objects.all().delete()
            sales_ct = content_type_cls.objects.get_for_model(
                apps.get_model("sales", "Sale")
            )
            legacy = permission_cls.objects.create(
                codename="sales.view", name="sales.view", content_type=sales_ct
            )
            user = user_cls(
                username="prune-guard",
                email="prune-guard@example.com",
                first_name="Guardia",
                last_name="De Podado",
            )
            user.save()
            override_cls.objects.create(user=user, permission=legacy)

            with pytest.raises(RuntimeError):
                migration_module._prune_legacy_rows(cast(Any, apps))
            assert permission_cls.objects.filter(codename="sales.view").exists()
        finally:
            _restore_leaf()


class TestMigrationShape:
    """Static properties of the 0006 migration declaration."""

    def test_migration_should_run_no_schema_operation(self) -> None:
        """It declares only ``RunPython``, so no table or column is created."""
        from django.db.migrations.operations.special import RunPython

        operations = migration_module.Migration.operations
        assert operations
        assert all(isinstance(operation, RunPython) for operation in operations)
