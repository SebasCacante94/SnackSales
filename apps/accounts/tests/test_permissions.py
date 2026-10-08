"""Tests for the permission catalog and permission-management services (ticket 12).

Covers the declarative catalog/seed, effective-permission resolution
(Groups union direct grants minus revoke overrides), the grant/revoke/
restore write paths with their idempotency and AuditLog integration, and
the service-layer guards. The permission services manage ``Usuario general``
targets only: any other target (Administrator, superuser) is rejected with
``PermissionNotEligibleForGroupError``, and so is any codename outside the
General User's eligible set.
"""

from typing import cast

import pytest
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType

from apps.accounts.exceptions import (
    PermissionManagementNotAllowedError,
    PermissionNotEligibleForGroupError,
    PermissionNotInCatalogError,
)
from apps.accounts.models import User, UserPermissionOverride
from apps.accounts.permissions import (
    ADMINISTRATOR_GROUP_NAME,
    CATALOG_CODENAMES,
    DEFAULT_GROUP_NAME,
    GENERAL_USER_ELIGIBLE_PERMISSIONS,
    GROUP_PERMISSIONS,
    PERMISSION_CATALOG,
    PERMISSIONS_MANAGEMENT_CODENAME,
    clear_user_permission,
    get_effective_permissions,
    has_permission,
    permission_states,
    restore_user_permission,
    set_user_permission,
    sync_permission_catalog,
)
from apps.accounts.tests.factories import AdminFactory, UserFactory
from apps.audit.models import AuditLog

EXPECTED_CATALOG = (
    "sales.create",
    "sales.view_own",
    "sales.update_own",
    "sales.cancel_own",
    "sales.view_all",
    "sales.update_all",
    "sales.cancel_all",
    "sales.export",
    "customers.view",
    "customers.create",
    "customers.update",
    "customers.deactivate",
    "products.view",
    "products.create",
    "products.update",
    "products.deactivate",
    "price_lists.view",
    "price_lists.create",
    "price_lists.update",
    "price_lists.manage_items",
    "price_lists.deactivate",
    "price_lists.set_default",
    "users.view",
    "users.create",
    "users.update",
    "users.deactivate",
    "users.permissions",
    "audit.view",
)


@pytest.fixture(autouse=True)
def _seeded_catalog() -> None:
    """Ensure the catalog and role Groups exist before every test.

    Idempotent, so it is safe to run on top of the migration-created seed.
    """
    sync_permission_catalog()


def _administrator_user() -> User:
    """Return a non-superuser Administrator (Administrador group member)."""
    user = UserFactory()
    user.groups.add(Group.objects.get(name=ADMINISTRATOR_GROUP_NAME))
    return cast(User, user)


def _general_user() -> User:
    """Return a manageable General User (Usuario general group member)."""
    user = UserFactory()
    user.groups.add(Group.objects.get(name=DEFAULT_GROUP_NAME))
    return cast(User, user)


def _state_by_codename(user: User) -> dict[str, object]:
    """Map each catalog codename to its PermissionState for ``user``."""
    return {state.codename: state for state in permission_states(user)}


@pytest.mark.django_db
class TestPermissionCatalog:
    """The catalog is the closed set of codenames defined in code."""

    def test_catalog_should_match_spec_codenames(self) -> None:
        """The 28 codenames match the spec-mvp permission catalog exactly."""
        assert [codename for codename, _name in PERMISSION_CATALOG] == list(
            EXPECTED_CATALOG
        )
        assert len(CATALOG_CODENAMES) == 28

    def test_catalog_codenames_should_be_unique(self) -> None:
        """No codename appears twice in the declared catalog."""
        assert len(set(CATALOG_CODENAMES)) == len(CATALOG_CODENAMES)

    def test_default_group_should_hold_the_vendor_base_set(self) -> None:
        """Usuario general is exactly the vendor base set.

        A Vendor may create Sales and view/update/cancel their own, plus read
        the Clients and Products those Sales need. The scope-specific
        ``sales.*_own`` codenames replace the old unscoped ``sales.update``/
        ``sales.cancel``: FR-020 already promises the Vendor those actions,
        and the services enforce them as final guards.
        """
        assert (
            frozenset(
                {
                    "sales.create",
                    "sales.view_own",
                    "sales.update_own",
                    "sales.cancel_own",
                    "customers.view",
                    "products.view",
                }
            )
            == GENERAL_USER_ELIGIBLE_PERMISSIONS
        )


@pytest.mark.django_db
class TestSyncPermissionCatalog:
    """sync_permission_catalog seeds Permissions and role Groups."""

    def test_sync_should_create_every_catalog_permission(self) -> None:
        """One Permission row per catalog codename, with a Spanish name."""
        rows = Permission.objects.filter(codename__in=CATALOG_CODENAMES)
        assert rows.count() == len(CATALOG_CODENAMES)
        for codename, name in PERMISSION_CATALOG:
            assert rows.get(codename=codename).name == name

    def test_sync_should_create_both_role_groups(self) -> None:
        """Both role Groups exist after seeding."""
        assert Group.objects.filter(name=ADMINISTRATOR_GROUP_NAME).exists()
        assert Group.objects.filter(name=DEFAULT_GROUP_NAME).exists()

    def test_sync_should_grant_the_administrador_composition(self) -> None:
        """The Administrador group holds exactly its declared composition.

        That is every catalog codename except the Vendor-only four
        (``sales.create`` and the ``sales.*_own`` trio), which an
        Administrator never holds.
        """
        group = Group.objects.get(name=ADMINISTRATOR_GROUP_NAME)
        granted = set(group.permissions.values_list("codename", flat=True))
        assert granted == set(GROUP_PERMISSIONS[ADMINISTRATOR_GROUP_NAME])

    def test_sync_should_grant_the_base_set_to_usuario_general(self) -> None:
        """The Usuario general group holds exactly the vendor base set."""
        group = Group.objects.get(name=DEFAULT_GROUP_NAME)
        granted = set(group.permissions.values_list("codename", flat=True))
        assert granted == set(GENERAL_USER_ELIGIBLE_PERMISSIONS)

    def test_sync_should_be_idempotent(self) -> None:
        """A second run changes nothing: same permission and grant counts."""

        def _snapshot() -> tuple[int, int, int]:
            return (
                Permission.objects.filter(codename__in=CATALOG_CODENAMES).count(),
                Group.objects.filter(
                    name__in=[ADMINISTRATOR_GROUP_NAME, DEFAULT_GROUP_NAME]
                ).count(),
                Group.objects.get(name=ADMINISTRATOR_GROUP_NAME).permissions.count(),
            )

        before = _snapshot()
        sync_permission_catalog()
        assert _snapshot() == before

    def test_sync_should_reconcile_manual_edits_to_a_declared_group(self) -> None:
        """The seed is bidirectional: a hand-added grant is removed.

        Reconciliation is to exactly ``GROUP_PERMISSIONS``, so a permission
        an operator added by hand to a declared role Group is dropped, not
        accumulated forever. Individual overrides (direct grants,
        ``UserPermissionOverride`` rows) are a different thing and are not
        touched - only Group composition is reconciled.
        """
        group = Group.objects.get(name=ADMINISTRATOR_GROUP_NAME)
        extra = Permission.objects.create(
            codename="custom.extra",
            name="Extra manual",
            content_type=ContentType.objects.get_for_model(User),
        )
        group.permissions.add(extra)
        sync_permission_catalog()
        group.refresh_from_db()
        assert not group.permissions.filter(codename="custom.extra").exists()
        assert set(group.permissions.values_list("codename", flat=True)) == set(
            GROUP_PERMISSIONS[ADMINISTRATOR_GROUP_NAME]
        )


@pytest.mark.django_db
class TestEffectivePermissions:
    """Effective = (Groups union direct grants) minus revoke overrides."""

    def test_usuario_general_should_hold_the_base_set(self) -> None:
        """A Usuario general member effectively holds exactly the base set."""
        user = UserFactory()
        user.groups.add(Group.objects.get(name=DEFAULT_GROUP_NAME))
        assert get_effective_permissions(user) == set(GENERAL_USER_ELIGIBLE_PERMISSIONS)

    def test_administrador_should_hold_every_catalog_permission(self) -> None:
        """An Administrador member effectively holds its declared composition."""
        user = _administrator_user()
        assert get_effective_permissions(user) == set(
            GROUP_PERMISSIONS[ADMINISTRATOR_GROUP_NAME]
        )

    def test_effective_should_union_group_and_direct_grants(self) -> None:
        """Group plus a direct grant for a permission outside the group.

        ``users.create`` is outside the vendor base set, so a direct grant of
        it on top of the Group is what makes the resolution a union rather
        than a duplicate. The permission services refuse non-eligible
        codenames, so the direct grant is created through the ORM - this test
        exercises the *resolution* (effective set), not the write path.
        """
        user = UserFactory()
        user.groups.add(Group.objects.get(name=DEFAULT_GROUP_NAME))
        user.user_permissions.add(Permission.objects.get(codename="users.create"))
        expected = set(GENERAL_USER_ELIGIBLE_PERMISSIONS) | {"users.create"}
        assert get_effective_permissions(user) == expected

    def test_revoke_override_should_beat_group_grant(self) -> None:
        """Clearing a permission the Group grants makes it ineffective."""
        user = _general_user()
        clear_user_permission(user, "sales.create", actor=AdminFactory())
        assert "sales.create" not in get_effective_permissions(user)
        assert "customers.view" in get_effective_permissions(user)

    def test_revoke_override_should_beat_direct_grant(self) -> None:
        """Revoking a directly granted permission flips it ineffective.

        A General User's eligible codenames are all group-granted, so the
        direct grant is built by revoking first and then granting (which adds
        the direct grant); the final revoke must still win over both.
        """
        user = UserFactory()
        user.groups.add(Group.objects.get(name=DEFAULT_GROUP_NAME))
        actor = AdminFactory()
        clear_user_permission(user, "sales.create", actor=actor)
        set_user_permission(user, "sales.create", grant=True, actor=actor)
        assert has_permission(user, "sales.create")
        clear_user_permission(user, "sales.create", actor=actor)
        assert not has_permission(user, "sales.create")

    def test_superuser_should_hold_every_catalog_permission(self) -> None:
        """Superusers bypass the grant bookkeeping entirely."""
        assert get_effective_permissions(AdminFactory()) == set(CATALOG_CODENAMES)

    def test_effective_should_include_catalog_codenames_only(self) -> None:
        """Auto-generated Django permissions never leak into the catalog set."""
        user = UserFactory()
        legacy = Permission.objects.get(codename="view_sale")
        user.user_permissions.add(legacy)
        assert get_effective_permissions(user) == set()

    def test_has_permission_should_be_false_for_non_catalog_codename(self) -> None:
        """A codename outside the catalog is never granted."""
        assert not has_permission(AdminFactory(), "sales.purge")

    def test_has_permission_should_be_false_when_inactive(self) -> None:
        """An inactive user holds nothing, superuser status notwithstanding."""
        superuser = AdminFactory(is_active=False)
        assert not has_permission(superuser, PERMISSIONS_MANAGEMENT_CODENAME)


@pytest.mark.django_db
class TestSetClearRestoreUserPermission:
    """Write paths: grant, clear, restore, and their idempotency + audit."""

    def test_grant_should_add_direct_permission_and_record_state(self) -> None:
        """Granting after a revoke adds a direct grant and audits the change.

        A General User's eligible codenames start group-granted, so the only
        reachable "grant" transition is from ``group+revoke`` to
        ``group+grant``: the direct grant is added and the override cleared.
        """
        target = _general_user()
        actor = AdminFactory()
        clear_user_permission(target, "sales.create", actor=actor)
        result = set_user_permission(target, "sales.create", grant=True, actor=actor)
        assert result.pk == target.pk
        target.refresh_from_db()
        assert target.user_permissions.filter(codename="sales.create").exists()
        row = (
            AuditLog.objects.filter(
                action=AuditLog.Action.PERMISSION_CHANGED,
                entity_id=target.pk,
                field="permission.sales.create",
            )
            .order_by("-created_at")
            .first()
        )
        assert row is not None
        assert row.user_id == actor.pk
        assert row.old_value == "group+revoke"
        assert row.new_value == "group+grant"

    def test_grant_when_already_effective_should_noop(self) -> None:
        """Re-granting an effective permission writes nothing and audits nothing."""
        target = _general_user()
        rows_before = AuditLog.objects.filter(entity_id=target.pk).count()
        set_user_permission(target, "sales.create", grant=True, actor=AdminFactory())
        target.refresh_from_db()
        assert not target.user_permissions.filter(codename="sales.create").exists()
        assert AuditLog.objects.filter(entity_id=target.pk).count() == rows_before

    def test_clear_should_remove_direct_and_add_override_with_state(self) -> None:
        """Clearing a direct grant records ``group+grant`` to ``group+revoke``."""
        target = _general_user()
        actor = AdminFactory()
        clear_user_permission(target, "sales.create", actor=actor)
        set_user_permission(target, "sales.create", grant=True, actor=actor)
        clear_user_permission(target, "sales.create", actor=actor)
        target.refresh_from_db()
        assert not target.user_permissions.filter(codename="sales.create").exists()
        assert UserPermissionOverride.objects.filter(
            user=target, permission__codename="sales.create"
        ).exists()
        row = (
            AuditLog.objects.filter(
                action=AuditLog.Action.PERMISSION_CHANGED,
                entity_id=target.pk,
                field="permission.sales.create",
            )
            .order_by("-created_at")
            .first()
        )
        assert row is not None
        assert row.old_value == "group+grant"
        assert row.new_value == "group+revoke"

    def test_clear_of_group_grant_should_record_group_revoke_state(self) -> None:
        """Clearing an inherited permission records ``group`` -> ``group+revoke``."""
        target = _general_user()
        clear_user_permission(target, "sales.create", actor=AdminFactory())
        row = AuditLog.objects.get(
            action=AuditLog.Action.PERMISSION_CHANGED,
            entity_id=target.pk,
            field="permission.sales.create",
        )
        assert row.old_value == "group"
        assert row.new_value == "group+revoke"

    def test_clear_when_not_effective_should_noop(self) -> None:
        """Revoking something already not effective performs no write and no audit."""
        target = _general_user()
        actor = AdminFactory()
        clear_user_permission(target, "sales.create", actor=actor)
        rows_before = AuditLog.objects.filter(entity_id=target.pk).count()
        clear_user_permission(target, "sales.create", actor=actor)
        assert AuditLog.objects.filter(entity_id=target.pk).count() == rows_before
        assert (
            UserPermissionOverride.objects.filter(
                user=target, permission__codename="sales.create"
            ).count()
            == 1
        )

    def test_grant_after_revoke_should_clear_override(self) -> None:
        """An explicit grant clears a standing revoke (grant overrides revoke)."""
        target = _general_user()
        actor = AdminFactory()
        clear_user_permission(target, "sales.create", actor=actor)
        assert not has_permission(target, "sales.create")
        set_user_permission(target, "sales.create", grant=True, actor=actor)
        target.refresh_from_db()
        assert has_permission(target, "sales.create")
        assert not UserPermissionOverride.objects.filter(
            user=target, permission__codename="sales.create"
        ).exists()
        row = (
            AuditLog.objects.filter(
                action=AuditLog.Action.PERMISSION_CHANGED,
                entity_id=target.pk,
                field="permission.sales.create",
            )
            .order_by("-created_at")
            .first()
        )
        assert row is not None
        assert row.old_value == "group+revoke"
        assert row.new_value == "group+grant"

    def test_restore_should_revert_to_group_only(self) -> None:
        """Restore removes direct grant and override, returning to inheritance."""
        target = _general_user()
        actor = AdminFactory()
        clear_user_permission(target, "sales.create", actor=actor)
        set_user_permission(target, "sales.create", grant=True, actor=actor)
        restore_user_permission(target, "sales.create", actor=actor)
        target.refresh_from_db()
        state = _state_by_codename(target)["sales.create"]
        assert state.group_grants == (DEFAULT_GROUP_NAME,)
        assert not state.direct_grant
        assert not state.revoked
        assert has_permission(target, "sales.create")
        assert state.source == "group"

    def test_restore_when_no_override_should_noop(self) -> None:
        """Restoring a pure group/inherited state performs no write."""
        target = _general_user()
        rows_before = AuditLog.objects.filter(entity_id=target.pk).count()
        restore_user_permission(target, "sales.create", actor=AdminFactory())
        assert AuditLog.objects.filter(entity_id=target.pk).count() == rows_before

    def test_unknown_codename_should_raise_not_in_catalog(self) -> None:
        """A codename outside the catalog is rejected on the write path."""
        with pytest.raises(PermissionNotInCatalogError):
            set_user_permission(
                UserFactory(), "sales.purge", grant=True, actor=AdminFactory()
            )


@pytest.mark.django_db
class TestPermissionManagementGuards:
    """Service-layer guards: actor authorization and the target/codename guard."""

    def test_non_manager_should_not_grant(self) -> None:
        """A user without users.permissions cannot manage."""
        actor = UserFactory()
        with pytest.raises(PermissionManagementNotAllowedError):
            set_user_permission(
                _general_user(), "sales.create", grant=True, actor=actor
            )

    def test_none_actor_should_not_grant(self) -> None:
        """Permission management is never a system-initiated action."""
        with pytest.raises(PermissionManagementNotAllowedError):
            set_user_permission(_general_user(), "sales.create", grant=True)

    def test_administrator_target_should_be_rejected(self) -> None:
        """An Administrator is not a manageable target under the new rules."""
        admin = _administrator_user()
        with pytest.raises(PermissionNotEligibleForGroupError):
            clear_user_permission(admin, PERMISSIONS_MANAGEMENT_CODENAME, actor=admin)

    def test_general_user_target_should_reject_a_non_eligible_codename(self) -> None:
        """A General User cannot be escalated with an Administrator codename."""
        target = _general_user()
        with pytest.raises(PermissionNotEligibleForGroupError):
            set_user_permission(
                target, "users.permissions", grant=True, actor=AdminFactory()
            )

    def test_superuser_target_should_be_rejected(self) -> None:
        """A superuser is not a manageable target: the services manage General Users."""
        superuser = AdminFactory()
        with pytest.raises(PermissionNotEligibleForGroupError):
            clear_user_permission(
                superuser, PERMISSIONS_MANAGEMENT_CODENAME, actor=superuser
            )


@pytest.mark.django_db
class TestPermissionAudit:
    """Permission transitions are audited atomically in the same transaction."""

    def test_audit_failure_should_rollback_grant(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failing audit write aborts the grant: no direct grant survives.

        The General User is first moved to ``group+revoke`` so the grant is a
        real transition; the failed grant must roll back to that state (the
        standing override is left intact, no direct grant is added).
        """
        from apps.audit.exceptions import AuditLogWriteError

        def explode(**_: object) -> AuditLog:
            raise AuditLogWriteError()

        target = _general_user()
        actor = AdminFactory()
        clear_user_permission(target, "sales.create", actor=actor)
        monkeypatch.setattr("apps.accounts.permissions.log_action", explode)
        with pytest.raises(AuditLogWriteError):
            set_user_permission(target, "sales.create", grant=True, actor=actor)
        target.refresh_from_db()
        assert not target.user_permissions.filter(codename="sales.create").exists()
        assert UserPermissionOverride.objects.filter(
            user=target, permission__codename="sales.create"
        ).exists()

    def test_audit_failure_should_rollback_clear(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failing audit write aborts the revoke: no override survives."""
        from django.contrib.auth.models import Group, Permission

        from apps.audit.exceptions import AuditLogWriteError

        def explode(**_: object) -> AuditLog:
            raise AuditLogWriteError()

        target = UserFactory()
        target.groups.add(Group.objects.get(name=DEFAULT_GROUP_NAME))
        actor = AdminFactory()
        actor.groups.add(Group.objects.get(name=ADMINISTRATOR_GROUP_NAME))
        actor.user_permissions.add(
            Permission.objects.get(codename=PERMISSIONS_MANAGEMENT_CODENAME)
        )
        monkeypatch.setattr("apps.accounts.permissions.log_action", explode)
        with pytest.raises(AuditLogWriteError):
            clear_user_permission(target, "sales.create", actor=actor)
        assert not UserPermissionOverride.objects.filter(user=target).exists()
        assert has_permission(target, "sales.create")
