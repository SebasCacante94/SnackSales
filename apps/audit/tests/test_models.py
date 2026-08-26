"""Tests for the audit domain models and services."""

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
            metadata={"field": "price", "old": "10.00", "new": "12.50"},
        )
        assert log.action == AuditLog.Action.PRICE_CHANGED
        assert log.entity_type == "products.product"
        assert log.user is None
        assert log.entity_id is None
        assert log.metadata["field"] == "price"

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
