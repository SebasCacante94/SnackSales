"""Re-run the permission catalog seed after adding the inventory codenames.

``PERMISSION_CATALOG`` gained the three stock-control codenames of ADR
0016 - ``inventory.view``, ``inventory.adjust`` and ``inventory.configure``
- taking the catalog from 28 to 31 codenames and ``Administrador`` from 24
to 27 (``Usuario general`` is deliberately unchanged: manual inventory
writes are Administrator-only and the Vendor's sale-derived movements
need no inventory permission, BR-033). The catalog is declared in code
and materialized by a data migration, so new codenames need a new data
migration to exist in an already-seeded database - editing the
already-applied ``accounts.0003``-``0006`` migrations would not re-run
them.

Calling the same idempotent ``sync_permission_catalog`` keeps one source
of truth: it creates only the missing ``Permission`` rows (anchored to
the new ``inventory.StockLevel`` model via the shared
``CATALOG_MODEL_LABELS`` prefix map) and reconciles the declared role
Groups to exactly their composition, never deleting a permission or a
manually-assigned membership, direct grant or revoke override.

No schema operation: a new codename is a row in Django's own
``auth_permission`` table; the tables it describes are created by
``inventory.0001_initial``, which this migration depends on so the
``inventory`` prefix resolves a real model.
"""

from __future__ import annotations

from django.db import migrations
from django.db.backends.base.schema import BaseDatabaseSchemaEditor
from django.db.migrations.state import StateApps

from apps.accounts.permissions import sync_permission_catalog


def seed_inventory_permissions(
    apps: StateApps, schema_editor: BaseDatabaseSchemaEditor
) -> None:
    """Materialize the three inventory codenames and refresh the role Groups.

    Args:
        apps: Historical app registry (unused; the shared seed uses live
            models so ContentTypes resolve regardless of migration order).
        schema_editor: Unused; present for the migration callable signature.
    """
    del apps, schema_editor
    sync_permission_catalog()


class Migration(migrations.Migration):
    """Attach the catalog-reseed data migration for the inventory codenames."""

    dependencies = [
        ("accounts", "0006_remap_permission_catalog"),
        ("inventory", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(
            seed_inventory_permissions,
            migrations.RunPython.noop,
        ),
    ]
