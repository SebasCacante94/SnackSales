"""Re-run the permission catalog seed after adding ``sales.export``.

``PERMISSION_CATALOG`` gained ``sales.export`` (ADR 0011): extracting the
sales dataset out of the system is a capability distinct from reading a
Sale on screen, so it is its own codename rather than a reuse of
``sales.view``. The catalog is declared in code and materialized by a data
migration, so a new codename needs a new data migration to exist in a
database that was already seeded - editing the already-applied
``accounts.0003`` or ``accounts.0004`` would not re-run them.

Calling the same idempotent ``sync_permission_catalog`` keeps one source
of truth: it creates only the missing ``Permission`` rows and adds only the
grants, never deleting a permission or a manually-assigned membership.
``Administrador`` picks the codename up by the "grants the whole catalog"
rule; ``Usuario general`` is deliberately left out, because
``DEFAULT_GROUP_PERMISSIONS`` does not change.

No schema operation: a new codename is a row in Django's own
``auth_permission`` table, so inventing a table for it would be inventing
something the framework already provides.
"""

from __future__ import annotations

from django.db import migrations
from django.db.backends.base.schema import BaseDatabaseSchemaEditor
from django.db.migrations.state import StateApps

from apps.accounts.permissions import sync_permission_catalog


def seed_sales_export_permission(
    apps: StateApps, schema_editor: BaseDatabaseSchemaEditor
) -> None:
    """Materialize ``sales.export`` and refresh both role Groups' grants.

    Args:
        apps: Historical app registry (unused; the shared seed uses live
            models so ContentTypes resolve regardless of migration order).
        schema_editor: Unused; present for the migration callable signature.
    """
    del apps, schema_editor
    sync_permission_catalog()


class Migration(migrations.Migration):
    """Attach the catalog-reseed data migration for the sales export."""

    dependencies = [
        ("accounts", "0004_seed_sales_update_permission"),
    ]

    operations = [
        migrations.RunPython(
            seed_sales_export_permission,
            migrations.RunPython.noop,
        ),
    ]
