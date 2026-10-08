"""Remap the permission catalog after the scope split and soft-action renames.

The catalog grew from 23 to 28 codenames and reshaped two families:

- ``sales.view`` / ``sales.update`` / ``sales.cancel`` split by scope into the
  per-owner ``sales.*_own`` trio (``Usuario general``) and the system-wide
  ``sales.*_all`` trio (``Administrador``).
- ``customers.delete``, ``products.delete`` and ``price_lists.delete`` were
  renamed to their soft-action verbs (``customers.deactivate``,
  ``products.deactivate``, ``price_lists.deactivate``), and pricing gained
  ``price_lists.manage_items`` and ``price_lists.set_default``.

The declared role Groups are reconciled by the shared, idempotent,
*bidirectional* seed (the same algorithm as
``apps.accounts.permissions.sync_permission_catalog``, reimplemented here
against the historical app registry so this migration loads no live model
classes): declaring is also *removing* - a Group keeps exactly its
composition in ``GROUP_PERMISSIONS``, which encodes the split on its own
(``Administrador`` -> ``*_all``, ``Usuario general`` -> ``*_own``). Direct
``user_permissions`` grants, ``UserPermissionOverride`` revokes, and the
membership of operator-created Groups are individual choices the seed must
never touch, so this migration moves those references onto successors
explicitly and only then deletes the now-unreferenced legacy ``Permission``
rows. The whole run is idempotent: on a fresh database (seeded by the
current-code ``0003``-``0005`` migrations) every legacy lookup finds
nothing, the seed is a no-op, and no row is deleted.

Reference migration order:

1. Seed the 28-codename catalog and reconcile the declared role Groups.
2. Remap any remaining Group memberships of legacy codenames, choosing the
   successor by the *holding* Group: ``Administrador`` inherits the ``*_all``
   scope, ``Usuario general`` the ``*_own``, and any operator-created Group -
   which has no declared role to guess from - conservatively inherits both.
3. Remap direct ``user_permissions`` grants the same way (a legacy grant
   becomes an explicit grant for *both* successors, because a User's direct
   grants are never repurposed from their Group).
4. Remap ``UserPermissionOverride`` revokes the same way (a split override
   becomes one override per successor so the revoke-wins guarantee survives;
   the unique ``(user, permission)`` constraint turns a repeated pass into a
   no-op).
5. Prune the leftover legacy ``Permission`` rows - but only after
   ``_assert_safe_to_prune`` demonstrates none of the six reference
   conditions still holds; a row that any surface still points at aborts the
   migration with an explicit error instead of being deleted under a live
   reference.
6. Re-run the seed once more so the declared Groups provably end at exactly
   their composition regardless of what the intermediate remaps touched.

The split/rename maps (``SALES_SPLIT``, ``RENAMES``) are frozen here as the
historical record of this transition; the live catalog data
(``PERMISSION_CATALOG``, ``GROUP_PERMISSIONS``) is imported as pure data
from ``apps.accounts.permission_catalog`` so migration and runtime share one
source of truth without the migration importing any live model.
"""

from __future__ import annotations

from typing import Any, cast

from django.db import migrations
from django.db.backends.base.schema import BaseDatabaseSchemaEditor
from django.db.migrations.state import StateApps

from apps.accounts.permission_catalog import (
    ADMINISTRATOR_GROUP_NAME,
    CATALOG_CODENAMES,
    CATALOG_MODEL_LABELS,
    DEFAULT_GROUP_NAME,
    GROUP_PERMISSIONS,
    PERMISSION_CATALOG,
)

#: Legacy sales codenames that split by scope, mapping to the two successors.
SALES_SPLIT: dict[str, tuple[str, str]] = {
    "sales.view": ("sales.view_own", "sales.view_all"),
    "sales.update": ("sales.update_own", "sales.update_all"),
    "sales.cancel": ("sales.cancel_own", "sales.cancel_all"),
}

#: Legacy delete codenames renamed to their soft-action verbs.
RENAMES: dict[str, str] = {
    "customers.delete": "customers.deactivate",
    "products.delete": "products.deactivate",
    "price_lists.delete": "price_lists.deactivate",
}

LEGACY_CODENAMES = frozenset(SALES_SPLIT) | frozenset(RENAMES)


def _models(apps: StateApps) -> dict[str, Any]:
    """Return the historical model classes this migration needs.

    Every model is resolved through ``apps.get_model`` (never imported from
    a live module) so the migration runs against the schema as it existed at
    ``accounts.0006``, per standard Django data-migration discipline.

    Args:
        apps: The historical app registry supplied to the migration callable.

    Returns:
        A mapping of short names to the historical model classes.
    """
    return {
        "Group": cast(Any, apps.get_model("auth", "Group")),
        "Permission": cast(Any, apps.get_model("auth", "Permission")),
        "ContentType": cast(Any, apps.get_model("contenttypes", "ContentType")),
        "User": cast(Any, apps.get_model("accounts", "User")),
        "UserPermissionOverride": cast(
            Any, apps.get_model("accounts", "UserPermissionOverride")
        ),
    }


def _prefix_of(codename: str) -> str:
    """Return the catalog prefix (``sales``) of a dotted codename."""
    return codename.split(".", 1)[0]


def _target_permissions(apps: StateApps, legacy: str) -> list[Any]:
    """Return the historical Permission rows a legacy grant becomes.

    Args:
        apps: Historical app registry.
        legacy: A legacy codename from ``LEGACY_CODENAMES``.

    Returns:
        The successor Permission rows: both scopes for a split, the renamed
        row for a delete-to-deactivate rename.
    """
    codenames: tuple[str, ...] = _successor_codenames(legacy)
    permission_cls = _models(apps)["Permission"]
    return list(permission_cls.objects.filter(codename__in=codenames))


def _successor_codenames(legacy: str) -> tuple[str, ...]:
    """Return the successors of a legacy codename: both scopes or the rename.

    Args:
        legacy: A legacy codename from ``LEGACY_CODENAMES``.

    Returns:
        The two split successors for a ``sales.*`` legacy codename, or the
        single renamed codename for a ``*_delete`` legacy codename.
    """
    split = SALES_SPLIT.get(legacy)
    if split is not None:
        return split
    return (RENAMES[legacy],)


def _group_scoped_successors(group_name: str, legacy: str) -> tuple[str, ...]:
    """Return the successor codenames a legacy grant becomes for ``group_name``.

    A declared role Group inherits the scope matching its composition
    (``Administrador`` -> ``*_all``, ``Usuario general`` -> ``*_own``); any
    other Group has no declared role to guess from and conservatively
    inherits both. A rename has exactly one successor regardless of scope.

    Args:
        group_name: Name of the Group currently holding the legacy grant.
        legacy: A legacy codename from ``LEGACY_CODENAMES``.

    Returns:
        The successor codenames to grant in place of ``legacy``.
    """
    renamed = RENAMES.get(legacy)
    if renamed is not None:
        return (renamed,)
    own, all_ = SALES_SPLIT[legacy]
    if group_name == ADMINISTRATOR_GROUP_NAME:
        return (all_,)
    if group_name == DEFAULT_GROUP_NAME:
        return (own,)
    return (own, all_)


def _seed_catalog(apps: StateApps) -> None:
    """Materialize the 28-codename catalog and reconcile the role Groups.

    The runtime equivalent is ``apps.accounts.permissions.sync_permission_catalog``;
    this is the same algorithm against the historical registry: create any
    missing catalog ``Permission`` row, then set each declared Group's
    permission set to exactly its ``GROUP_PERMISSIONS`` composition - adding
    missing grants and *removing* grants that do not belong. Overrides and
    direct grants are never touched here.

    Args:
        apps: Historical app registry.
    """
    models = _models(apps)
    prefix_to_type: dict[str, Any] = {}
    for prefix, model_label in CATALOG_MODEL_LABELS.items():
        app_label, model = model_label.split(".", 1)
        prefix_to_type[prefix] = models["ContentType"].objects.get_for_model(
            apps.get_model(app_label, model)
        )
    for codename, name in PERMISSION_CATALOG:
        models["Permission"].objects.get_or_create(
            codename=codename,
            content_type=prefix_to_type[_prefix_of(codename)],
            defaults={"name": name},
        )
    for group_name, composition in GROUP_PERMISSIONS.items():
        group, _created = models["Group"].objects.get_or_create(name=group_name)
        group.permissions.set(
            models["Permission"].objects.filter(codename__in=composition)
        )


def _remap_group_memberships(apps: StateApps) -> None:
    """Move every remaining legacy Group membership to its successors.

    The seed already reconciles the declared Groups, so only operator-created
    Groups can still hold a legacy codename here; give each the conservative
    replacement chosen by ``_group_scoped_successors`` so no capability
    silently disappears.

    Args:
        apps: Historical app registry.
    """
    models = _models(apps)
    for legacy in LEGACY_CODENAMES:
        holders = list(
            models["Group"].objects.filter(permissions__codename=legacy).distinct()
        )
        for group in holders:
            successors = _group_scoped_successors(group.name, legacy)
            group.permissions.remove(*group.permissions.filter(codename=legacy))
            group.permissions.add(
                *models["Permission"].objects.filter(codename__in=successors)
            )


def _remap_direct_grants(apps: StateApps) -> None:
    """Move every legacy direct grant on a User to its successors."""
    models = _models(apps)
    for legacy in LEGACY_CODENAMES:
        targets = list(
            models["Permission"].objects.filter(
                codename__in=_successor_codenames(legacy)
            )
        )
        for user in (
            models["User"].objects.filter(user_permissions__codename=legacy).distinct()
        ):
            user.user_permissions.remove(*user.user_permissions.filter(codename=legacy))
            user.user_permissions.add(*targets)


def _remap_overrides(apps: StateApps) -> None:
    """Move every legacy revoke override to its successors.

    A split override becomes one override per successor; the unique
    ``(user, permission)`` constraint turns a repeated pass into a no-op.

    Args:
        apps: Historical app registry.
    """
    models = _models(apps)
    for legacy in LEGACY_CODENAMES:
        targets = _target_permissions(apps, legacy)
        for override in models["UserPermissionOverride"].objects.filter(
            permission__codename=legacy
        ):
            for target in targets:
                models["UserPermissionOverride"].objects.get_or_create(
                    user=override.user,
                    permission=target,
                )
            override.delete()


def _assert_safe_to_prune(row: Any, models: dict[str, Any]) -> None:
    """Raise if any surface still references the legacy ``Permission`` row.

    Six conditions must all hold before a leftover row may be deleted - three
    storage surfaces, the two declared role Groups called out separately, and
    the row's own identity:

    1. no ``auth_group_permissions`` join row references it;
    2. no ``auth_user_user_permissions`` join row references it;
    3. no ``UserPermissionOverride`` revoke references it;
    4. ``Administrador`` does not grant it (declared-Group surfaces are
       checked explicitly, not only through the aggregate in 1);
    5. ``Usuario general`` does not grant it;
    6. it is a known legacy codename and not a live catalog row, so the
       prune can never delete a current permission.

    Args:
        row: The historical ``Permission`` row about to be deleted.
        models: The mapping from ``_models``.

    Raises:
        RuntimeError: If any condition fails, naming the row and the surfaces
            that still reference it.
    """
    conditions: dict[str, bool] = {
        "no group membership holds it": not models["Group"]
        .permissions.through.objects.filter(permission=row)
        .exists(),
        "no direct grant holds it": not models["User"]
        .user_permissions.through.objects.filter(permission=row)
        .exists(),
        "no revoke override targets it": not models["UserPermissionOverride"]
        .objects.filter(permission=row)
        .exists(),
        f"{ADMINISTRATOR_GROUP_NAME} does not grant it": not models["Group"]
        .objects.filter(name=ADMINISTRATOR_GROUP_NAME, permissions=row)
        .exists(),
        f"{DEFAULT_GROUP_NAME} does not grant it": not models["Group"]
        .objects.filter(name=DEFAULT_GROUP_NAME, permissions=row)
        .exists(),
        "it is legacy, not a live catalog row": (
            row.codename in LEGACY_CODENAMES and row.codename not in CATALOG_CODENAMES
        ),
    }
    if not all(conditions.values()):
        failing = [name for name, holds in conditions.items() if not holds]
        raise RuntimeError(
            f"Refusing to prune legacy Permission {row.codename!r} while "
            f"conditions still fail: {', '.join(failing)}"
        )


def _prune_legacy_rows(apps: StateApps) -> None:
    """Delete leftover legacy Permission rows once nothing references them."""
    models = _models(apps)
    for row in models["Permission"].objects.filter(codename__in=LEGACY_CODENAMES):
        _assert_safe_to_prune(row, models)
        row.delete()


def remap_permission_catalog(
    apps: StateApps, schema_editor: BaseDatabaseSchemaEditor
) -> None:
    """Run the six-pass catalog remap described in the module docstring.

    Args:
        apps: Historical app registry.
        schema_editor: Unused; present for the migration callable signature.
    """
    del schema_editor
    _seed_catalog(apps)
    if (
        not _models(apps)["Permission"]
        .objects.filter(codename__in=LEGACY_CODENAMES)
        .exists()
    ):
        return
    _remap_group_memberships(apps)
    _remap_direct_grants(apps)
    _remap_overrides(apps)
    _prune_legacy_rows(apps)
    _seed_catalog(apps)


class Migration(migrations.Migration):
    """Attach the catalog remap data migration for the scope split and renames."""

    dependencies = [
        ("accounts", "0005_seed_sales_export_permission"),
        ("customers", "0001_initial"),
        ("products", "0001_initial"),
        ("pricing", "0001_initial"),
        ("sales", "0001_initial"),
        ("audit", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(
            remap_permission_catalog,
            migrations.RunPython.noop,
        ),
    ]
