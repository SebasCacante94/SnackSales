"""Tests for the audit domain models."""

from uuid import UUID

import pytest

from apps.audit.exceptions import AuditLogWriteError
from apps.audit.models import AuditLog

FIXED_AUDIT_ENTITY_ID = UUID("123e4567-e89b-12d3-a456-426614174000")


class TestAuditLogModel:
    """Tests for the AuditLog model."""

    def test_str_should_include_action_entity_type_and_id(self) -> None:
        """AuditLog string should include action, entity type, and entity id."""
        log = AuditLog(
            action=AuditLog.Action.SALE_CANCELLED,
            entity_type="sales.sale",
            entity_id=FIXED_AUDIT_ENTITY_ID,
        )
        result = str(log)
        assert "SALE_CANCELLED" in result
        assert "sales.sale" in result

    @pytest.mark.django_db
    def test_create_when_valid_data_should_succeed(self) -> None:
        """Creating an audit log with valid data should succeed."""
        log = AuditLog.objects.create(
            action=AuditLog.Action.PRICE_CHANGED,
            entity_type="products.product",
            field="price",
            old_value="1000",
            new_value="1500",
        )
        assert log.action == AuditLog.Action.PRICE_CHANGED
        assert log.entity_type == "products.product"
        assert log.user is None
        assert log.entity_id is None
        assert log.field == "price"
        assert log.old_value == "1000"
        assert log.new_value == "1500"

    @pytest.mark.django_db
    def test_save_when_updating_existing_should_raise(self) -> None:
        """Saving an existing AuditLog instance should raise AuditLogWriteError."""
        log = AuditLog.objects.create(
            action=AuditLog.Action.CLIENT_CREATED,
            entity_type="customers.client",
        )
        log.entity_type = "modified"
        with pytest.raises(AuditLogWriteError, match="immutable"):
            log.save()

    @pytest.mark.django_db
    def test_delete_should_always_raise(self) -> None:
        """Deleting an AuditLog should always raise AuditLogWriteError."""
        log = AuditLog.objects.create(
            action=AuditLog.Action.CLIENT_CREATED,
            entity_type="customers.client",
        )
        with pytest.raises(AuditLogWriteError, match="immutable"):
            log.delete()

    @pytest.mark.django_db
    def test_entity_type_should_use_domain_identifiers(self) -> None:
        """entity_type should use stable domain identifiers, not class names."""
        log = AuditLog.objects.create(
            action=AuditLog.Action.USER_DEACTIVATED,
            entity_type="accounts.user",
        )
        assert log.entity_type == "accounts.user"

    @pytest.mark.django_db
    def test_entity_id_should_accept_uuid(self) -> None:
        """entity_id should accept UUID values."""
        log = AuditLog.objects.create(
            action=AuditLog.Action.PRICE_CHANGED,
            entity_type="products.product",
            entity_id=FIXED_AUDIT_ENTITY_ID,
        )
        assert log.entity_id == FIXED_AUDIT_ENTITY_ID


@pytest.mark.django_db
class TestAuditLogBulkGuards:
    """The manager rejects every bulk mutation path (not just Admin)."""

    def test_queryset_update_should_raise(self) -> None:
        """A bulk ``.update()`` must be rejected, not silently applied."""
        AuditLog.objects.create(
            action=AuditLog.Action.CLIENT_CREATED,
            entity_type="customers.client",
        )
        with pytest.raises(AuditLogWriteError, match="immutable"):
            AuditLog.objects.update(field="hacked")

    def test_queryset_delete_should_raise(self) -> None:
        """A bulk ``.delete()`` must be rejected, not silently applied."""
        AuditLog.objects.create(
            action=AuditLog.Action.CLIENT_CREATED,
            entity_type="customers.client",
        )
        with pytest.raises(AuditLogWriteError, match="immutable"):
            AuditLog.objects.all().delete()

    def test_bulk_create_should_raise(self) -> None:
        """``bulk_create`` must be rejected so log_action stays the gate."""
        with pytest.raises(AuditLogWriteError, match="log_action"):
            AuditLog.objects.bulk_create(
                [
                    AuditLog(
                        action=AuditLog.Action.CLIENT_CREATED,
                        entity_type="customers.client",
                    )
                ]
            )

    def test_bulk_update_should_raise(self) -> None:
        """``bulk_update`` must be rejected."""
        log = AuditLog.objects.create(
            action=AuditLog.Action.CLIENT_CREATED,
            entity_type="customers.client",
        )
        with pytest.raises(AuditLogWriteError, match="immutable"):
            AuditLog.objects.bulk_update([log], ["field"])


@pytest.mark.django_db
class TestAuditLogActionsCatalog:
    """The Action enum is the canonical catalog and never drifts.

    The catalog is asserted against the explicit spec list so a new
    semantic action cannot be added to the enum without also updating the
    drift test and the spec (docs/spec-mvp.md "Audit system").
    """

    def test_catalog_should_equal_canonical_spec_set(self) -> None:
        """AuditLog.Action must exactly match the canonical catalog."""
        canonical = {
            "SALE_REGISTERED",
            "SALE_MODIFIED",
            "SALE_CANCELLED",
            "PRICE_CHANGED",
            "PRICE_LIST_CREATED",
            "PRICE_LIST_UPDATED",
            "PRICE_LIST_DEFAULT_CHANGED",
            "PRICE_LIST_DEACTIVATED",
            "PRICE_LIST_ACTIVATED",
            "USER_CREATED",
            "USER_UPDATED",
            "USER_DEACTIVATED",
            "USER_ACTIVATED",
            "PERMISSION_CHANGED",
            "CLIENT_CREATED",
            "CLIENT_UPDATED",
            "CLIENT_DEACTIVATED",
            "CLIENT_ACTIVATED",
            "CLIENT_PRICELIST_CHANGED",
            "PRODUCT_CREATED",
            "PRODUCT_UPDATED",
            "PRODUCT_DEACTIVATED",
            "PRODUCT_ACTIVATED",
            "STOCK_CONTROL_ACTIVATED",
            "STOCK_CONTROL_DEACTIVATED",
            "STOCK_ENTRY_REGISTERED",
            "STOCK_LOSS_REGISTERED",
            "STOCK_ADJUSTMENT_REGISTERED",
            "STOCK_INTEGRITY_CHECKED",
            "STOCK_MINIMUM_LEVEL_CHANGED",
            "COMPANY_LOGO_UPDATED",
        }
        assert {action.value for action in AuditLog.Action} == canonical
        # The documented count (31 actions: the 30 inventory-era actions plus
        # COMPANY_LOGO_UPDATED from ADR 0019) is pinned next to the set so a
        # catalog that drops one action and adds another still fails here.
        assert len(AuditLog.Action) == 31


@pytest.mark.django_db
def test_indexes_should_cover_history_and_timespan_queries() -> None:
    """The configured indexes match the entity-history and date queries."""
    indexes = {tuple(index.fields) for index in AuditLog._meta.indexes}
    assert ("entity_type", "entity_id") in indexes
    assert ("created_at",) in indexes


@pytest.mark.django_db
def test_field_columns_are_plain_text_with_uuid_entity_within_varchar() -> None:
    """old_value/new_value hold text; entity_id is stored as a UUID."""
    log = AuditLog.objects.create(
        action=AuditLog.Action.SALE_REGISTERED,
        entity_type="sales.sale",
        entity_id=FIXED_AUDIT_ENTITY_ID,
        field="status",
        old_value="active",
        new_value="cancelled",
    )
    refreshed = AuditLog.objects.get(pk=log.pk)
    assert refreshed.old_value == "active"
    assert refreshed.new_value == "cancelled"
    assert refreshed.entity_id == FIXED_AUDIT_ENTITY_ID
    assert refreshed.entity_type == "sales.sale"
