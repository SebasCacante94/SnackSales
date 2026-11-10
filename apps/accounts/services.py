"""Application-layer services for the accounts domain.

Use cases for user management and activation/deactivation live here.
Each auditable operation persists its domain write and emits the
corresponding AuditLog row in the same transaction, so a sensitive
operation can never commit without its audit trail. Permission-catalog
management is deliberately out of scope for this module - it belongs to
the permissions ticket (12).

The Usuarios module's read seam lives here too: ``user_status`` derives the
one account state the screens, badges and action matrices speak, and the
queryset helpers (``general_user_queryset``, ``apply_user_status_filter``)
reproduce ``is_general_user`` and the Invitación-pendiente predicate in the
database without diverging from their Python twins.

``user = actor, not subject`` applies here: the acting Administrator is
the AuditLog ``user``, while the affected User is the ``entity``.
"""

from __future__ import annotations

from django.contrib.auth.hashers import UNUSABLE_PASSWORD_PREFIX
from django.contrib.auth.models import Group, Permission
from django.db import transaction
from django.db.models import QuerySet, TextChoices

from apps.accounts.exceptions import (
    PrivilegeChangeNotAllowedError,
    UserNameRequiredError,
)
from apps.accounts.models import User
from apps.accounts.permission_catalog import (
    ADMINISTRATOR_GROUP_NAME,
    DEFAULT_GROUP_NAME,
)
from apps.audit.models import AuditLog
from apps.audit.services import log_action

USER_ENTITY_TYPE = "accounts.user"

#: Fields that grant or take away administrative power. Only a superuser
#: may change them (ticket 02); changing them is a privilege escalation, not
#: an ordinary profile edit.
PRIVILEGE_FIELDS = ("is_staff", "is_superuser")


USER_UPDATE_ACTIONS: dict[str, AuditLog.Action] = {
    "email": AuditLog.Action.USER_UPDATED,
    "first_name": AuditLog.Action.USER_UPDATED,
    "last_name": AuditLog.Action.USER_UPDATED,
    "is_staff": AuditLog.Action.PERMISSION_CHANGED,
    "is_superuser": AuditLog.Action.PERMISSION_CHANGED,
}


class UserStatus(TextChoices):
    """Derived account state the Usuarios module displays.

    The stored facts are ``is_active`` and whether the password is usable;
    this is the single vocabulary turning them into the three states the
    list, detail and action matrix speak, so no template re-derives the
    condition.
    """

    ACTIVE = "active", "Activo"
    PENDING_INVITATION = "pending_invitation", "Invitación pendiente"
    INACTIVE = "inactive", "Inactivo"


def user_status(user: User) -> UserStatus:
    """Return the derived account state of ``user``.

    ``INACTIVE`` wins over the password dimension: a deactivated account is
    Inactivo whether or not it ever had a usable password. An active account
    whose password is not usable has not completed its activation yet
    (Invitación pendiente); an active one with a usable password is Activo.
    """
    if not user.is_active:
        return UserStatus.INACTIVE
    if user.has_usable_password():
        return UserStatus.ACTIVE
    return UserStatus.PENDING_INVITATION


def general_user_queryset(*, actor: User | None = None) -> QuerySet[User]:
    """Return the Users the Usuarios module manages.

    The queryset twin of ``is_general_user``: members of the ``Usuario
    general`` group that neither hold the ``Administrador`` group nor are
    superusers. ``actor`` (the acting Administrator) is excluded so the list
    never offers to manage the person looking at it; pass ``None`` to skip
    that exclusion.
    """
    queryset = (
        User.objects.filter(groups__name=DEFAULT_GROUP_NAME)
        .exclude(is_superuser=True)
        .exclude(groups__name=ADMINISTRATOR_GROUP_NAME)
    )
    if actor is not None:
        queryset = queryset.exclude(pk=actor.pk)
    return queryset


def apply_user_status_filter(
    queryset: QuerySet[User], status: UserStatus | None
) -> QuerySet[User]:
    """Narrow ``queryset`` to one derived account state.

    ``None`` is the "Todos" option and performs no narrowing. ``ACTIVE`` is
    ``is_active=True`` and therefore *includes* Invitación pendiente, which
    is the list's default view. ``PENDING_INVITATION`` is an active account
    whose password is not usable, expressed as "the stored hash starts with
    Django's unusable-password prefix" - the queryset twin of ``not
    has_usable_password()``, using Django's own constant rather than a copied
    literal.
    """
    if status is None:
        return queryset
    if status is UserStatus.ACTIVE:
        return queryset.filter(is_active=True)
    if status is UserStatus.INACTIVE:
        return queryset.filter(is_active=False)
    return queryset.filter(
        is_active=True, password__startswith=UNUSABLE_PASSWORD_PREFIX
    )


def create_user(
    *,
    email: str,
    first_name: str,
    last_name: str,
    is_active: bool = True,
    is_staff: bool = False,
    is_superuser: bool = False,
    instance: User | None = None,
    actor: User | None = None,
) -> User:
    """Create and persist a new User with an audit record.

    Normalizes the email to lowercase and strips the required name fields,
    enforcing the same name invariant the model carries in its
    ``CheckConstraint`` (a Vendor's first/last name is displayed on the
    Receipt, FR-019). The ``instance`` parameter lets Django Admin persist
    the exact form-bound instance (with the already-set UUIDv7 pk and
    encrypted password) so the form object and the persisted row stay
    identical, mirroring ``create_pricelist``.

    Args:
        email: Login email (lowercased and stripped).
        first_name: Required first name.
        last_name: Required last name.
        is_active: Whether the account starts active.
        is_staff: Whether the account may access Django Admin.
        is_superuser: Whether the account has unrestricted power (reserved
            for the business owner).
        instance: Optional already-constructed User to persist instead of
            building a fresh one (Django Admin add flow).
        actor: The Administrator performing the creation.

    Returns:
        The newly created, already-persisted User.

    Raises:
        UserNameRequiredError: If any required name field is blank after
            stripping surrounding whitespace.
    """
    stripped_first_name = first_name.strip()
    stripped_last_name = last_name.strip()
    if not stripped_first_name or not stripped_last_name:
        raise UserNameRequiredError()

    user = instance or User()
    user.email = email.strip().lower()
    user.username = user.email
    user.first_name = stripped_first_name
    user.last_name = stripped_last_name
    user.is_active = is_active
    user.is_staff = is_staff
    user.is_superuser = is_superuser
    with transaction.atomic():
        user.save()
        log_action(
            user=actor,
            action=AuditLog.Action.USER_CREATED,
            entity_type=USER_ENTITY_TYPE,
            entity_id=user.pk,
        )
    return user


def create_general_user(
    *,
    email: str,
    first_name: str,
    last_name: str,
    actor: User | None = None,
) -> User:
    """Create a new General User (Vendor) with an unusable password and audit.

    The account is created active but with an unusable password, so it enters
    the "Invitación pendiente" state. The user is assigned to the
    ``Usuario general`` group which carries the base Vendor catalog
    permissions. No password is generated or exposed; the created user must
    activate their account via the activation link flow.

    Args:
        email: Login email (lowercased and stripped, must be unique).
        first_name: Required first name.
        last_name: Required last name.
        actor: The Administrator performing the creation.

    Returns:
        The newly created, already-persisted User in the "Invitación pendiente"
        state (active, unusable password, member of ``Usuario general``).

    Raises:
        UserNameRequiredError: If any required name field is blank after
            stripping surrounding whitespace.
    """
    stripped_first_name = first_name.strip()
    stripped_last_name = last_name.strip()
    if not stripped_first_name or not stripped_last_name:
        raise UserNameRequiredError()

    user = User()
    user.email = email.strip().lower()
    user.username = user.email
    user.first_name = stripped_first_name
    user.last_name = stripped_last_name
    user.is_active = True
    user.set_unusable_password()

    default_group = Group.objects.get(name=DEFAULT_GROUP_NAME)
    with transaction.atomic():
        user.save()
        user.groups.add(default_group)
        log_action(
            user=actor,
            action=AuditLog.Action.USER_CREATED,
            entity_type=USER_ENTITY_TYPE,
            entity_id=user.pk,
        )
    return user


def deactivate_user(user: User, *, actor: User | None = None) -> User:
    """Soft-deactivate a User so they cannot log in anymore.

    Deactivation is reversible and never touches historical Sale data
    (BR-009, same invariant as Client/Product). The operation is logically
    idempotent: deactivating an already-inactive User returns immediately
    without writing or emitting another audit row.

    Note: deactivation does not invalidate already-issued sessions (a
    confirmed, deliberate scope decision - see spec-mvp Out of Scope), so
    a Vendor mid-session can finish an in-progress sale; they are only
    blocked at the next login attempt.

    Args:
        user: The User to deactivate.
        actor: The Administrator performing the deactivation.

    Returns:
        The deactivated User (persisted as is_active=False) or unchanged.
    """
    if not user.is_active:
        return user
    with transaction.atomic():
        user.is_active = False
        user.save(update_fields=["is_active"])
        log_action(
            user=actor,
            action=AuditLog.Action.USER_DEACTIVATED,
            entity_type=USER_ENTITY_TYPE,
            entity_id=user.pk,
            field="is_active",
            old_value=True,
            new_value=False,
        )
    return user


def activate_user(user: User, *, actor: User | None = None) -> User:
    """Re-activate a previously deactivated User.

    Deactivation is reversible, so this returns a User to an active state.
    The operation is logically idempotent: activating an already-active
    User returns immediately without writing or emitting another audit row.

    Args:
        user: The User to activate.
        actor: The Administrator performing the reactivation.

    Returns:
        The activated User (persisted as is_active=True) or unchanged.
    """
    if user.is_active:
        return user
    with transaction.atomic():
        user.is_active = True
        user.save(update_fields=["is_active"])
        log_action(
            user=actor,
            action=AuditLog.Action.USER_ACTIVATED,
            entity_type=USER_ENTITY_TYPE,
            entity_id=user.pk,
            field="is_active",
            old_value=False,
            new_value=True,
        )
    return user


def update_user(
    user: User,
    *,
    email: str,
    first_name: str,
    last_name: str,
    is_staff: bool,
    is_superuser: bool,
    actor: User | None = None,
) -> User:
    """Update a User's identity fields and permission toggles through the service.

    Editing a User has no business rules beyond the non-blank name invariant
    shared with creation (a Vendor's first/last name is displayed on the
    Receipt, FR-019). ``is_active`` is intentionally not handled here - it
    is a separate lifecycle operation routed through
    ``activate_user``/``deactivate_user`` so the semantic event is emitted
    exactly once. ``is_staff`` / ``is_superuser`` are permission-scoped and
    therefore recorded as ``PERMISSION_CHANGED`` (one row per changed field).

    Changing either privilege flag is an escalation, so it is rejected unless
    the actor is a superuser (``actor=None`` is not one). The guard fires
    only on a *real* change: resubmitting the current value is a no-op and
    passes, which is what lets a General-User edit force both flags to
    ``False`` without tripping it.

    This function diffs the given instance against the submitted values, so
    the caller must hand over the *persisted* row (Django Admin re-fetches
    it, since the form-bound instance already holds the new values) - the
    per-field diff and its ``USER_UPDATED``/``PERMISSION_CHANGED`` rows are
    the audit wiring for Admin edits.

    Args:
        user: The persisted User instance to update.
        email: The new login email (lowercased and stripped).
        first_name: The new first name (required).
        last_name: The new last name (required).
        is_staff: The new staff flag.
        is_superuser: The new superuser flag.
        actor: The Administrator performing the update.

    Returns:
        The updated, already-persisted User.

    Raises:
        UserNameRequiredError: If any required name field is blank after
            stripping surrounding whitespace.
        PrivilegeChangeNotAllowedError: If a privilege flag actually changes
            and ``actor`` is not a superuser. Nothing is written or audited.
    """
    stripped_email = email.strip().lower()
    stripped_first_name = first_name.strip()
    stripped_last_name = last_name.strip()
    if not stripped_first_name or not stripped_last_name:
        raise UserNameRequiredError()

    new_values: dict[str, str | bool] = {
        "email": stripped_email,
        "first_name": stripped_first_name,
        "last_name": stripped_last_name,
        "is_staff": is_staff,
        "is_superuser": is_superuser,
    }
    changed_fields = [
        field for field in new_values if getattr(user, field) != new_values[field]
    ]
    changes_a_privilege = any(field in changed_fields for field in PRIVILEGE_FIELDS)
    if changes_a_privilege and (actor is None or not actor.is_superuser):
        raise PrivilegeChangeNotAllowedError()
    old_values = {field: getattr(user, field) for field in changed_fields}
    for field in changed_fields:
        setattr(user, field, new_values[field])

    with transaction.atomic():
        if changed_fields:
            user.save(update_fields=changed_fields)
            for field in changed_fields:
                log_action(
                    user=actor,
                    action=USER_UPDATE_ACTIONS[field],
                    entity_type=USER_ENTITY_TYPE,
                    entity_id=user.pk,
                    field=field,
                    old_value=old_values[field],
                    new_value=new_values[field],
                )
    return user


def update_general_user(
    user: User,
    *,
    email: str,
    first_name: str,
    last_name: str,
    actor: User | None = None,
) -> User:
    """Update a General User's identity fields, never its state or privileges.

    Thin wrapper over ``update_user`` for the "Editar usuario" screen
    (ticket 06): it preserves the existing per-field ``USER_UPDATED`` audit
    wiring unchanged and keeps the ``update_user`` contract intact for its
    other consumers (Django Admin). It forces ``is_staff=False`` and
    ``is_superuser=False`` - a no-op for a General User, which is exactly why
    it never trips ``PrivilegeChangeNotAllowedError`` even when the actor is
    a non-superuser - and leaves ``is_active`` untouched: state changes are a
    separate lifecycle operation routed through ``activate_user`` /
    ``deactivate_user``.

    Args:
        user: The persisted User to update.
        email: The new login email (lowercased and stripped).
        first_name: The new first name (required).
        last_name: The new last name (required).
        actor: The Administrator performing the update.

    Returns:
        The updated, already-persisted User.

    Raises:
        UserNameRequiredError: If any required name field is blank after
            stripping surrounding whitespace.
    """
    return update_user(
        user,
        email=email,
        first_name=first_name,
        last_name=last_name,
        is_staff=False,
        is_superuser=False,
        actor=actor,
    )


def update_own_profile(
    user: User,
    *,
    first_name: str,
    last_name: str,
    actor: User,
) -> User:
    """Update a User's own name fields, and only their own.

    The self-service seam of the "Mi perfil" screen (ADR 0013): a User edits
    their own Nombre and Apellido without an Administrator. It delegates to
    the existing ``update_user``, handing it the User's **current** email and
    current ``is_staff``/``is_superuser`` flags, so those values never change
    and the call cannot trip ``PrivilegeChangeNotAllowedError`` even when the
    actor is not a superuser - and a superuser is never demoted on save.

    It deliberately does **not** reuse ``update_general_user``, which forces
    both flags to ``False`` and would degrade a privileged account. The
    narrow signature is the security boundary: email, ``is_active``,
    ``is_staff``, ``is_superuser``, groups and permissions are not accepted
    as arguments, so an adulterated POST with extra keys is rejected rather
    than applied. The edit target is the caller's own persisted row, never a
    value submitted in the request.

    Per-field ``USER_UPDATED`` audit rows come from ``update_user`` with
    ``actor`` as the actor. A submission with no real change is a silent
    no-op at the data boundary: nothing is written and nothing is audited.

    Args:
        user: The persisted User editing their own profile.
        first_name: The new first name (required).
        last_name: The new last name (required).
        actor: The User performing the update (the account holder themselves).

    Returns:
        The updated, already-persisted User (or the unchanged one on a no-op).

    Raises:
        UserNameRequiredError: If any name field is blank after stripping
            surrounding whitespace. Nothing is written or audited.
    """
    return update_user(
        user,
        email=user.email,
        first_name=first_name,
        last_name=last_name,
        is_staff=user.is_staff,
        is_superuser=user.is_superuser,
        actor=actor,
    )


def apply_user_permissions(
    user: User,
    *,
    target_group_names: set[str],
    target_permission_codenames: set[str],
    actor: User | None = None,
) -> User:
    """Apply a User's group and user-permission memberships and audit each change.

    Group membership plus individual user permissions form the effective
    permission vector (FR-005, FR-006, BR-010 - a User's effective
    permissions are the union of their Groups' permissions and their direct
    ``user_permissions``), so every membership add/remove is a sensitive
    operation and is recorded as one ``PERMISSION_CHANGED`` row per changed
    group (``field="group.<name>"``) or permission
    (``field="permission.<codename>"``), old/new as booleans.

    This is the service seam Django Admin calls instead of ``form.save_m2m``:
    the service owns both the membership write and its audit trail, and
    submitting an unchanged membership set performs no write and emits no
    rows.

    Args:
        user: The persisted User whose memberships are being set.
        target_group_names: The exact set of group names the User must end
            up with (the form's submitted selection).
        target_permission_codenames: The exact set of permission codenames
            the User must end up with.
        actor: The Administrator performing the change.

    Returns:
        The User with the target memberships applied.
    """
    old_group_names = set(user.groups.values_list("name", flat=True))
    old_permission_codenames = set(
        user.user_permissions.values_list("codename", flat=True)
    )
    with transaction.atomic():
        if old_group_names != target_group_names:
            user.groups.set(Group.objects.filter(name__in=target_group_names))
        if old_permission_codenames != target_permission_codenames:
            user.user_permissions.set(
                Permission.objects.filter(codename__in=target_permission_codenames)
            )
        for group_name in sorted(old_group_names ^ target_group_names):
            was_member = group_name in old_group_names
            log_action(
                user=actor,
                action=AuditLog.Action.PERMISSION_CHANGED,
                entity_type=USER_ENTITY_TYPE,
                entity_id=user.pk,
                field=f"group.{group_name}",
                old_value=was_member,
                new_value=not was_member,
            )
        for codename in sorted(old_permission_codenames ^ target_permission_codenames):
            had_permission = codename in old_permission_codenames
            log_action(
                user=actor,
                action=AuditLog.Action.PERMISSION_CHANGED,
                entity_type=USER_ENTITY_TYPE,
                entity_id=user.pk,
                field=f"permission.{codename}",
                old_value=had_permission,
                new_value=not had_permission,
            )
    return user
