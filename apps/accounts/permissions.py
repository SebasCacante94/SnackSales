"""Declarative permission catalog and permission-management services.

The permission catalog is defined in code (spec-mvp "Permission catalog",
US 59-62): 28 ``Permission`` entries with explicit dotted codenames such
as ``sales.create``, declared as pure data in
``apps.accounts.permission_catalog``. Roles map to Django's built-in
``Group`` model - the two seed Groups and their exact composition live in
``GROUP_PERMISSIONS``, the single source of truth for group grants, the
codenames the permission management screen may touch, and the catalog seed.
A User's effective permissions are the union of their Groups' permissions
and their direct ``user_permissions`` grants (FR-005, FR-006, BR-010).

The sale permissions are split by scope: the ``*_own`` codenames
(``sales.view_own``, ``sales.update_own``, ``sales.cancel_own``) cover a
Vendor's own Sales and belong to the ``Usuario general`` group, while the
``*_all`` codenames cover every Sale and belong to the ``Administrador``
group. ``sales.create`` also belongs to ``Usuario general`` only: the
Vendor registers Sales; the Administrator reviews them.

Overrides are three-way, which Django's boolean M2M storage cannot express
on its own: direct grants live in ``user.user_permissions`` (positive),
explicit revokes of inherited permissions live in ``UserPermissionOverride``
rows (negative), and the effective vector is revoke-wins: ``(group OR
direct) AND NOT revoked``. Because a state is not a boolean - a permission
can be group-granted, directly granted, revoked, or any combination - each
real transition emits one ``PERMISSION_CHANGED`` AuditLog row carrying a
deterministic state string (``none``, ``group``, ``grant``, ``group+grant``,
``revoke``, ``group+revoke``, ``grant+revoke``, ``group+grant+revoke``)
rather than a true/false pair.

``sync_permission_catalog`` is the shared, idempotent and *bidirectional*
seed called by the ``0003`` and ``0006`` data migrations: it creates any
missing catalog Permission, ensures both role Groups exist, and reconciles
each declared Group's permissions to exactly its composition in
``GROUP_PERMISSIONS`` (adding missing grants and removing grants that do not
belong). Only Group memberships are reconciled - direct
``user_permissions`` grants and ``UserPermissionOverride`` rows are never
touched by the seed, because they are individual overrides, not group
composition.

The permission management services (``set_user_permission``,
``clear_user_permission``, ``restore_user_permission``) only ever operate
on ``Usuario general`` targets. The target guard runs first: an
Administrator, a superuser, or any other non-General User is rejected with
``PermissionNotEligibleForGroupError`` before a write happens, because the
module manages General Users, not administrative accounts. Then the
codename guard runs: a General User can legitimately hold only its six
base codenames plus individual overrides of them, so any other codename is
rejected with the same error (``GENERAL_USER_ELIGIBLE_PERMISSIONS``).

Concurrency note: the permission management screen (``accounts:user_permissions``)
is an admin-only, low-concurrency interface. The service functions read the
current state outside the transaction (``_state_of``) then perform writes
inside ``transaction.atomic()``. The ``UserPermissionOverride`` model has a
unique constraint on ``(user, permission)`` and M2M operations on
``user_permissions`` are atomic, so concurrent modifications cannot corrupt
data - the final state is always valid (one of the eight ``PermissionState``
combinations). A more strict ``select_for_update`` lock is not justified for
this use case.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import wraps
from typing import Any, cast

from django.apps import apps as django_apps
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpRequest

from apps.accounts.exceptions import (
    PermissionManagementNotAllowedError,
    PermissionNotEligibleForGroupError,
    PermissionNotInCatalogError,
)
from apps.accounts.models import User, UserPermissionOverride
from apps.accounts.permission_catalog import (
    ADMINISTRATOR_GROUP_NAME,
    CATALOG_CODENAMES,
    CATALOG_MODEL_LABELS,
    CATALOG_PERMISSION_NAMES,
    DEFAULT_GROUP_NAME,
    GENERAL_USER_ELIGIBLE_PERMISSIONS,
    GROUP_PERMISSIONS,
    PERMISSION_CATALOG,
    PERMISSIONS_MANAGEMENT_CODENAME,
)
from apps.accounts.services import USER_ENTITY_TYPE
from apps.audit.models import AuditLog
from apps.audit.services import log_action

#: Explicit re-exports of the pure catalog data. ``permissions.py`` keeps the
#: catalog names as its own public API (every existing ``from
#: apps.accounts.permissions import ...`` site is unchanged) while the data
#: itself lives in ``permission_catalog`` so the runtime module and the data
#: migrations share one source of truth. ``__all__`` marks them as exports
#: for mypy strict (``--no-implicit-reexport``).
__all__ = [
    "ADMINISTRATOR_GROUP_NAME",
    "CATALOG_CODENAMES",
    "CATALOG_MODEL_LABELS",
    "CATALOG_PERMISSION_NAMES",
    "DEFAULT_GROUP_NAME",
    "GENERAL_USER_ELIGIBLE_PERMISSIONS",
    "GROUP_PERMISSIONS",
    "PERMISSIONS_MANAGEMENT_CODENAME",
    "PERMISSION_CATALOG",
]


@dataclass(frozen=True, slots=True)
class PermissionState:
    """The three-way storage state of one catalog permission for a User.

    Attributes:
        codename: The catalog permission identifier (e.g. ``sales.create``).
        name: The user-facing Spanish name of the permission.
        group_grants: Sorted names of the Groups that grant this permission
            to the User.
        direct_grant: Whether the User holds a direct ``user_permissions``
            grant.
        revoked: Whether an explicit ``UserPermissionOverride`` revokes the
            permission regardless of grants (revoke always wins).
    """

    codename: str
    name: str
    group_grants: tuple[str, ...] = ()
    direct_grant: bool = False
    revoked: bool = False

    @property
    def effective(self) -> bool:
        """Return whether the User effectively holds this permission."""
        return (bool(self.group_grants) or self.direct_grant) and not self.revoked

    @property
    def source(self) -> str:
        """Return the deterministic state string used in AuditLog records.

        Tokens are always ordered ``group``, ``grant``, ``revoke`` so the
        same storage state always serializes to the same string
        (e.g. ``group+revoke``).
        """
        tokens = []
        if self.group_grants:
            tokens.append("group")
        if self.direct_grant:
            tokens.append("grant")
        if self.revoked:
            tokens.append("revoke")
        return "+".join(tokens) or "none"


def _prefix_of(codename: str) -> str:
    """Return the catalog prefix (``sales``) of a dotted codename."""
    return codename.split(".", 1)[0]


def _content_type_for_prefix(prefix: str) -> ContentType:
    """Return the ContentType hosting a catalog prefix's permissions.

    Resolves the owning model through the app registry and lets Django
    create the ContentType row lazily, so the seed migration can run before
    every owned app's schema migrations without importing domain models.
    """
    model_label = CATALOG_MODEL_LABELS.get(prefix)
    if model_label is None:
        raise PermissionNotInCatalogError(prefix)
    model = django_apps.get_model(model_label)
    return ContentType.objects.get_for_model(model)


def _catalog_permission(codename: str) -> Permission:
    """Return the Permission row for a catalog codename, creating it if absent.

    The catalog is seeded by migration ``0003``; ``get_or_create`` keeps the
    service self-healing in any environment where the seed has not run.
    """
    if codename not in CATALOG_CODENAMES:
        raise PermissionNotInCatalogError(codename)
    permission, _created = Permission.objects.get_or_create(
        codename=codename,
        content_type=_content_type_for_prefix(_prefix_of(codename)),
        defaults={"name": CATALOG_PERMISSION_NAMES[codename]},
    )
    return permission


def sync_permission_catalog() -> None:
    """Seed the catalog Permissions and reconcile role Groups, bidirectionally.

    For every catalog codename it creates the Permission row if absent, then
    for each role Group declared in ``GROUP_PERMISSIONS`` it sets the Group's
    permissions to exactly the declared composition - adding missing grants
    and *removing* grants that do not belong. This is the "remove" half of
    bidirectional: when the catalog changes a role's composition (e.g. a
    codename split or rename), re-running the seed leaves the Group matching
    the declaration instead of accumulating stale grants forever.

    Direct ``user_permissions`` grants and ``UserPermissionOverride`` rows
    are never touched - they are individual overrides, not group composition,
    and reconciliation must not silently free anyone's explicit choices.

    Design note: this function lives in the runtime permission module (not a
    separate migration-only module) because:
    - The catalog definition (PERMISSION_CATALOG) is the single source of
      truth; the seed must use exactly the same data.
    - It uses the live app registry to resolve ContentTypes, which allows
      the migration to run before every owned app's schema migrations without
      importing domain models - a standard Django pattern for data migrations
      that create Permission rows.
    - It is idempotent, so calling it at runtime (e.g. for self-healing in an
      environment where the seed migration hasn't run) is safe.
    """
    for codename, name in PERMISSION_CATALOG:
        Permission.objects.get_or_create(
            codename=codename,
            content_type=_content_type_for_prefix(_prefix_of(codename)),
            defaults={"name": name},
        )
    for group_name, composition in GROUP_PERMISSIONS.items():
        group, _created = Group.objects.get_or_create(name=group_name)
        group.permissions.set(Permission.objects.filter(codename__in=composition))


def _state_of(user: User, codename: str) -> PermissionState:
    """Return the storage state of one catalog permission for ``user``."""
    if codename not in CATALOG_CODENAMES:
        raise PermissionNotInCatalogError(codename)
    group_names = tuple(
        sorted(
            user.groups.filter(permissions__codename=codename).values_list(
                "name", flat=True
            )
        )
    )
    return PermissionState(
        codename=codename,
        name=CATALOG_PERMISSION_NAMES[codename],
        group_grants=group_names,
        direct_grant=user.user_permissions.filter(codename=codename).exists(),
        revoked=user.permission_overrides.filter(
            permission__codename=codename
        ).exists(),
    )


def permission_states(user: User) -> list[PermissionState]:
    """Return the storage state of every catalog permission, in catalog order.

    Serves the permission-management screen: for each catalog permission the
    caller gets its source (Groups, direct grant, revoke override), whether
    it is currently effective, and the deterministic ``source`` string used
    to decide which actions apply and to build audit values.
    """
    group_grants: dict[str, set[str]] = {}
    for group in user.groups.prefetch_related("permissions"):
        for permission in group.permissions.filter(codename__in=CATALOG_CODENAMES):
            group_grants.setdefault(permission.codename, set()).add(group.name)
    direct_grants = {
        codename
        for codename in user.user_permissions.values_list("codename", flat=True)
        if codename in CATALOG_CODENAMES
    }
    revoked = {
        codename
        for codename in user.permission_overrides.values_list(
            "permission__codename", flat=True
        )
        if codename in CATALOG_CODENAMES
    }
    return [
        PermissionState(
            codename=codename,
            name=name,
            group_grants=tuple(sorted(group_grants.get(codename, set()))),
            direct_grant=codename in direct_grants,
            revoked=codename in revoked,
        )
        for codename, name in PERMISSION_CATALOG
    ]


def get_effective_permissions(user: User) -> set[str]:
    """Return the set of catalog codenames ``user`` effectively holds.

    Effective = (Group permissions union direct grants) minus explicit
    revoke overrides (BR-010; a revoke always wins). A superuser bypasses
    the grant bookkeeping entirely and holds every catalog permission.
    Only catalog codenames are ever returned; legacy/per-model Django
    permissions (e.g. the auto-generated ``view_sale``) are invisible here.
    """
    if user.is_superuser:
        return set(CATALOG_CODENAMES)
    granted = set(
        user.groups.filter(permissions__codename__in=CATALOG_CODENAMES).values_list(
            "permissions__codename", flat=True
        )
    )
    granted.update(
        codename
        for codename in user.user_permissions.values_list("codename", flat=True)
        if codename in CATALOG_CODENAMES
    )
    revoked = {
        codename
        for codename in user.permission_overrides.values_list(
            "permission__codename", flat=True
        )
        if codename in CATALOG_CODENAMES
    }
    return granted - revoked


def has_permission(user: User, codename: str) -> bool:
    """Return whether an active ``user`` effectively holds a catalog permission.

    The permission-check seam for services and custom views: an inactive
    User never holds permissions, a superuser holds every catalog codename,
    and any other codename must be in the effective set. Codenames outside
    the catalog are rejected (``False``), never silently granted.
    """
    if not user.is_active or codename not in CATALOG_CODENAMES:
        return False
    if user.is_superuser:
        return True
    return codename in get_effective_permissions(user)


ViewDecorator = Callable[[Callable[..., Any]], Callable[..., Any]]
"""Type of decorators that wrap a view callable, e.g. ``login_required``.

Shared across the custom views (sales, customers, products) that gate
catalog permissions with a list of decorators; ``require_catalog_permission``
below is one such decorator. Kept here, next to the decorator it types,
rather than duplicated per app.
"""


def require_catalog_permission(
    codename: str,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Raise 403 unless ``request.user`` effectively holds a catalog codename.

    This is the view-layer enforcement seam for custom (non-Admin) views
    that gate a Ticket 12 catalog permission: it checks ``has_permission``
    and raises ``PermissionDenied`` when the user does not hold the codename.
    Django's auto-generated model permissions (e.g. ``add_sale``) are never
    consulted - they are not part of the catalog and would deny a real
    ``Usuario general`` User who only inherits catalog codenames (AGENTS.md
    sections 3 and 10). Place it after ``login_required`` in a decorator
    list; view functions receive ``request.user`` and are typed to ``User``.
    """

    def decorator(view_func: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(view_func)
        def wrapper(request: Any, *args: Any, **kwargs: Any) -> Any:
            if not has_permission(cast(User, request.user), codename):
                raise PermissionDenied
            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator


def require_any_catalog_permission(
    *codenames: str,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Raise 403 unless ``request.user`` effectively holds one of ``codenames``.

    The sales split makes an operation reachable through two codenames with
    different scopes: ``sales.view_own`` (a Vendor, scoped to their own
    Sales) and ``sales.view_all`` (an Administrator, any Sale). A shared
    route that serves both roles gates on either with this decorator and
    leaves the ownership decision to the view (``_load_sale_for_actor``),
    which must not rely on the URL naming a role.

    Like ``require_catalog_permission`` it consults only the Ticket 12
    catalog via ``has_permission`` (never Django's auto-generated model
    permissions); place it after ``login_required``.
    """

    def decorator(view_func: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(view_func)
        def wrapper(request: Any, *args: Any, **kwargs: Any) -> Any:
            user = cast(User, request.user)
            if not any(has_permission(user, codename) for codename in codenames):
                raise PermissionDenied
            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator


class CatalogPermissionAdminMixin:
    """Re-root Django Admin permission hooks onto catalog codenames.

    Django Admin gates every ModelAdmin through its four permission hooks,
    which by default consult Django's auto-generated per-model permissions
    (``view_client``, ``add_client``, ...). Those are not part of the
    Ticket 12 catalog, so a non-superuser Administrator in the
    ``Administrador`` group - which holds only catalog codenames - could
    never open four of the six admin modules (AGENTS.md section 10). This
    mixin maps each hook to a configurable catalog codename via
    ``has_permission``, inheriting its semantics for free: inactive Users
    are denied, superusers bypass to the full catalog, and revoke-wins
    overrides still apply.

    Subclasses set the four ``catalog_*_codename`` attributes. Delete maps
    to the catalog's soft-deactivation verbs (e.g. ``users.deactivate``),
    since every admin delete path delegates to the services that only
    ever soft-deactivate. The audit admin is not changed: it overrides the
    hooks itself to stay fully read-only (AGENTS.md section 10).
    """

    catalog_view_codename: str = ""
    catalog_add_codename: str = ""
    catalog_change_codename: str = ""
    catalog_delete_codename: str = ""

    def has_view_permission(self, request: HttpRequest, obj: Any | None = None) -> bool:
        """Return whether the acting user holds the catalog view codename."""
        del obj
        return has_permission(cast(User, request.user), self.catalog_view_codename)

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Return whether the acting user holds the catalog create codename."""
        return has_permission(cast(User, request.user), self.catalog_add_codename)

    def has_change_permission(
        self, request: HttpRequest, obj: Any | None = None
    ) -> bool:
        """Return whether the acting user holds the catalog update codename."""
        del obj
        return has_permission(cast(User, request.user), self.catalog_change_codename)

    def has_delete_permission(
        self, request: HttpRequest, obj: Any | None = None
    ) -> bool:
        """Return whether the acting user holds the catalog delete codename."""
        del obj
        return has_permission(cast(User, request.user), self.catalog_delete_codename)


def _require_permission_manager(actor: User | None) -> None:
    """Raise unless ``actor`` may manage other users' permissions.

    Managing permissions is itself gated on the ``users.permissions``
    catalog permission, checked at the service layer so it holds even if a
    caller bypasses the UI. ``None`` is never an authorized actor - this is
    a human-administered action, not a system-initiated one.
    """
    if actor is None or not has_permission(actor, PERMISSIONS_MANAGEMENT_CODENAME):
        raise PermissionManagementNotAllowedError()


def _require_eligible_for_general_user(user: User, codename: str) -> None:
    """Raise unless ``user`` is a manageable General User and ``codename`` fits.

    Two guards, in order:

    1. The target guard: only ``Usuario general`` Users are managed by the
       permission services. An Administrator, a superuser, or any other
       non-General User is rejected, regardless of the codename.
    2. The codename guard: a General User can legitimately hold only
       ``GENERAL_USER_ELIGIBLE_PERMISSIONS``; any other catalog codename is
       rejected so the target is never silently escalated into a second role.

    Both failures raise ``PermissionNotEligibleForGroupError`` and happen
    before any write is attempted.
    """
    if not is_general_user(user) or codename not in GENERAL_USER_ELIGIBLE_PERMISSIONS:
        raise PermissionNotEligibleForGroupError(codename)


def is_general_user(user: User) -> bool:
    """Return whether ``user`` is a General User managed by the Usuarios module.

    A General User is a ``Usuario general`` group member who is not a
    superuser and does not simultaneously hold the ``Administrador`` group.
    Only these Users are managed by the module's screens and can receive
    activation links; the module's routes 404 for any other target.
    """
    if user.is_superuser:
        return False
    group_names = set(user.groups.values_list("name", flat=True))
    return (
        DEFAULT_GROUP_NAME in group_names
        and ADMINISTRATOR_GROUP_NAME not in group_names
    )


def _set_override(user: User, codename: str) -> None:
    """Record an explicit revoke override for ``codename`` (idempotent)."""
    UserPermissionOverride.objects.get_or_create(
        user=user,
        permission=_catalog_permission(codename),
    )


def _clear_override(user: User, codename: str) -> None:
    """Remove any explicit revoke override for ``codename`` (idempotent)."""
    UserPermissionOverride.objects.filter(
        user=user,
        permission__codename=codename,
    ).delete()


def _log_transition(
    user: User,
    codename: str,
    old_state: PermissionState,
    new_state: PermissionState,
    actor: User | None,
) -> None:
    """Record one PERMISSION_CHANGED row for a real permission transition.

    The old/new values are the deterministic state strings (``source``), not
    booleans, because the three-way override model cannot be reduced to a
    true/false without losing which source changed.
    """
    log_action(
        user=actor,
        action=AuditLog.Action.PERMISSION_CHANGED,
        entity_type=USER_ENTITY_TYPE,
        entity_id=user.pk,
        field=f"permission.{codename}",
        old_value=old_state.source,
        new_value=new_state.source,
    )


def set_user_permission(
    user: User,
    permission_codename: str,
    *,
    grant: bool = True,
    actor: User | None = None,
) -> User:
    """Grant/revoke a catalog permission on ``user`` and audit the transition.

    ``grant=True`` is an explicit grant: the permission is added to
    ``user.user_permissions`` and any standing revoke override is cleared,
    so the user ends up effectively holding the permission (the write-path
    half of "grant overrides revoke"). ``grant=False`` is an explicit revoke:
    any direct grant is removed and a revoke override is recorded so the
    permission stays revoked even if a Group later grants it (and on read,
    "revoke overrides grant"). Both paths are idempotent - a grant when the
    permission is already effective, or a revoke when it is already not,
    performs no write and emits no AuditLog row.

    Because these services manage General Users only, ``permission_codename``
    must be one of ``GENERAL_USER_ELIGIBLE_PERMISSIONS``
    (``PermissionNotEligibleForGroupError``); the management screen exposes
    grant/revoke actions only on those rows. Each real change is recorded
    inside the same transaction as the write, with the acting Administrator
    as ``user`` and the affected User as the ``entity``.

    Args:
        user: The User whose permission is being changed.
        permission_codename: A catalog codename (e.g. ``sales.create``).
        grant: Whether to grant (True) or revoke (False) the permission.
        actor: The Administrator performing the change; must effectively hold
            ``users.permissions``.

    Returns:
        The User, with the transition applied (or unchanged when idempotent).

    Raises:
        PermissionNotInCatalogError: If ``permission_codename`` is not part
            of the catalog.
        PermissionNotEligibleForGroupError: If ``permission_codename`` is not
            eligible for a General User.
        PermissionManagementNotAllowedError: If ``actor`` is None or does not
            hold ``users.permissions``.
    """
    state = _state_of(user, permission_codename)
    _require_eligible_for_general_user(user, permission_codename)
    _require_permission_manager(actor)
    if grant:
        if state.effective:
            return user
        with transaction.atomic():
            _clear_override(user, permission_codename)
            user.user_permissions.add(_catalog_permission(permission_codename))
            _log_transition(
                user,
                permission_codename,
                state,
                _state_of(user, permission_codename),
                actor,
            )
        return user
    return clear_user_permission(user, permission_codename, actor=actor)


def clear_user_permission(
    user: User,
    permission_codename: str,
    *,
    actor: User | None = None,
) -> User:
    """Revoke a catalog permission on ``user``, explicitly (see set_user_permission).

    The revoke half of ``set_user_permission(user, codename, grant=False)``
    lives here: any direct grant is removed and a revoke override is
    recorded, so the permission stays revoked even if a Group later grants
    it (and on read, "revoke overrides grant"). Idempotent when the
    permission is already not effective. ``permission_codename`` must be
    one of ``GENERAL_USER_ELIGIBLE_PERMISSIONS``.
    """
    state = _state_of(user, permission_codename)
    _require_eligible_for_general_user(user, permission_codename)
    _require_permission_manager(actor)
    if not state.effective:
        return user
    with transaction.atomic():
        user.user_permissions.remove(_catalog_permission(permission_codename))
        _set_override(user, permission_codename)
        _log_transition(
            user,
            permission_codename,
            state,
            _state_of(user, permission_codename),
            actor,
        )
    return user


def restore_user_permission(
    user: User,
    permission_codename: str,
    *,
    actor: User | None = None,
) -> User:
    """Clear direct-grant and revoke overrides, returning to pure inheritance.

    Opposite of both grant and revoke: removes any direct grant and any
    revoke override, so the state falls back to whatever the User's Groups
    alone grant (``group``/``none``). It is the "Restaurar" action of the
    management screen, used to undo an individual override without flipping
    the effective result the opposite way. Idempotent when the state carries
    no override (pure ``group`` or ``none``).

    Args:
        user: The User whose override is being cleared.
        permission_codename: A catalog codename (e.g. ``sales.create``).
        actor: The Administrator performing the change; must effectively hold
            ``users.permissions``.

    Returns:
        The User, with the overrides cleared (or unchanged when idempotent).

    Raises:
        PermissionNotInCatalogError: If ``permission_codename`` is not part
            of the catalog.
        PermissionNotEligibleForGroupError: If ``permission_codename`` is not
            eligible for a General User.
        PermissionManagementNotAllowedError: If ``actor`` is None or does not
            hold ``users.permissions``.
    """
    state = _state_of(user, permission_codename)
    _require_eligible_for_general_user(user, permission_codename)
    _require_permission_manager(actor)
    if not state.direct_grant and not state.revoked:
        return user
    with transaction.atomic():
        user.user_permissions.remove(_catalog_permission(permission_codename))
        _clear_override(user, permission_codename)
        _log_transition(
            user,
            permission_codename,
            state,
            _state_of(user, permission_codename),
            actor,
        )
    return user
