"""Create the single CompanyLogo row with no logo and circular shape.

The singleton exists from the initial schema so every service can lock and
update it and no code path ever has to create or delete it (ADR 0019). The
fixed UUID is written literally because migrations do not import live models.
Reversing the migration is deliberately a no-op: the identity row is part of
the schema's contract, not data a deployment may remove.
"""

from __future__ import annotations

from uuid import UUID

from django.db import migrations
from django.db.backends.base.schema import BaseDatabaseSchemaEditor
from django.db.migrations.state import StateApps

COMPANY_LOGO_ID = UUID("00000000-0000-0000-0000-000000000001")


def seed_company_logo(apps: StateApps, schema_editor: BaseDatabaseSchemaEditor) -> None:
    """Create the singleton without files and with the circular shape.

    ``get_or_create`` keeps the seed safe if a database already carries the
    row (for example after a manual restoration), and never overwrites a live
    logo with the initial state.

    Args:
        apps: Historical app registry.
        schema_editor: Unused; present for the migration callable signature.
    """
    del schema_editor
    company_logo = apps.get_model("company", "CompanyLogo")
    company_logo.objects.get_or_create(
        id=COMPANY_LOGO_ID,
        defaults={
            "shape": "circle",
            "version": 0,
            "master": "",
            "display": "",
            "small": "",
            "updated_at": None,
        },
    )


class Migration(migrations.Migration):
    """Seed the CompanyLogo singleton row."""

    dependencies = [
        ("company", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(seed_company_logo, migrations.RunPython.noop),
    ]
