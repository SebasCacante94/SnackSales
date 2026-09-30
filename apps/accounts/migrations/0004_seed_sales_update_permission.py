"""Re-run the permission catalog seed after adding ``sales.update``.

``PERMISSION_CATALOG`` gained ``sales.update`` and the ``Usuario general``
base group gained ``sales.update`` and ``sales.cancel``. The catalog is
declared in code and materialized by a data migration, so a new codename
needs a new data migration to exist in a database that was already seeded -
editing the already-applied ``accounts.0003`` would not re-run it.

Calling the same idempotent ``sync_permission_catalog`` keeps one source of
truth: it creates only the missing ``Permission`` rows and adds only the
grants, never deleting a permission or a manually-assigned membership.
"""

from __future__ import annotations

from django.db import migrations
from django.db.backends.base.schema import BaseDatabaseSchemaEditor
from django.db.migrations.state import StateApps

from apps.accounts.permissions import sync_permission_catalog


def seed_added_sales_permissions(
    apps: StateApps, schema_editor: BaseDatabaseSchemaEditor
) -> None:
    """Materialize ``sales.update`` and refresh both role Groups' grants.

    Args:
        apps: Historical app registry (unused; the shared seed uses live
            models so ContentTypes resolve regardless of migration order).
        schema_editor: Unused; present for the migration callable signature.
    """
    del apps, schema_editor
    sync_permission_catalog()


class Migration(migrations.Migration):
    """Attach the catalog-reseed data migration for the sales split."""

    dependencies = [
        ("accounts", "0003_seed_permission_catalog"),
    ]

    operations = [
        migrations.RunPython(
            seed_added_sales_permissions,
            migrations.RunPython.noop,
        ),
    ]
