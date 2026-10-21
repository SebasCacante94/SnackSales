"""Shared test seam for revoking a catalog permission.

The permission services (``apps.accounts.permissions``) only manage General
Users, so an Administrator's revoke cannot go through them: it has to be
expressed directly as a ``UserPermissionOverride`` row - the very row the
services write, reached through the ORM instead of through a service that
refuses to touch an Administrator.

This lives at the repo root's ``tests`` package next to ``dates.py``,
``markup.py`` and ``sessions.py`` for the same reason they do: it is a seam
shared by more than one app's suites, it asserts on no HTTP boundary, and it
builds no domain object. It is here rather than in an app's ``factories.py``
because the permission catalog belongs to ``accounts`` while the suites that
need it are spread across the whole project.
"""

from __future__ import annotations

from django.contrib.auth.models import Permission

from apps.accounts.models import User, UserPermissionOverride


def revoke_permission(user: User, codename: str) -> None:
    """Record an explicit revoke of ``codename`` against ``user``.

    Args:
        user: The account losing the permission.
        codename: The catalog codename to revoke (e.g. ``"sales.view_all"``).

    Raises:
        Permission.DoesNotExist: If the codename is not in the catalog, which
            would mean the caller asked for a permission the system does not
            have - a broken test, not a broken permission.
    """
    UserPermissionOverride.objects.create(
        user=user,
        permission=Permission.objects.get(codename=codename),
    )
