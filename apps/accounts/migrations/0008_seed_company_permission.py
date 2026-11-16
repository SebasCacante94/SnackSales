"""Re-run the permission catalog seed after adding ``company.manage_logo``.

``PERMISSION_CATALOG`` gained the one company-identity codename of ADR 0019,
taking the catalog from 31 to 32 and ``Administrador`` from 27 to 28
(``Usuario general`` is deliberately unchanged: the Vendor sees the identity
but never manages it). The catalog is declared in code and materialized by a
data migration, so a new codename needs a new data migration for an
already-seeded database - editing the applied ``accounts.0007`` would not
re-run it.

Calling the same idempotent ``sync_permission_catalog`` keeps one source of
truth: it creates the missing ``Permission`` row (anchored to the new
``company.CompanyLogo`` model through the shared ``CATALOG_MODEL_LABELS``
prefix map) and reconciles the declared role Groups to exactly their
composition, never deleting a permission or a manually assigned membership,
direct grant or revoke override.

No schema operation: a codename is a row in Django's own
``auth_permission`` table; the table it describes is created by
``company.0001_initial``, which this migration depends on so the ``company``
prefix resolves a real model.
"""

from __future__ import annotations

from django.db import migrations
from django.db.backends.base.schema import BaseDatabaseSchemaEditor
from django.db.migrations.state import StateApps

from apps.accounts.permissions import sync_permission_catalog


def seed_company_permission(
    apps: StateApps, schema_editor: BaseDatabaseSchemaEditor
) -> None:
    """Materialize ``company.manage_logo`` and refresh the role Groups.

    Args:
        apps: Historical app registry (unused; the shared seed uses live
            models so ContentTypes resolve regardless of migration order).
        schema_editor: Unused; present for the migration callable signature.
    """
    del apps, schema_editor
    sync_permission_catalog()


class Migration(migrations.Migration):
    """Attach the catalog-reseed data migration for the company codename."""

    dependencies = [
        ("accounts", "0007_seed_inventory_permissions"),
        ("company", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(
            seed_company_permission,
            migrations.RunPython.noop,
        ),
    ]
