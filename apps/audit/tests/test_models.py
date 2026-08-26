"""Tests for the audit AuditLog model."""

import pytest

from apps.audit.models import AuditLog


class TestAuditLogModel:
    """Tests for the AuditLog model."""

    def test_str_representation(self) -> None:
        """AuditLog string should include action, entity type, and entity id."""
        log = AuditLog(
            action=AuditLog.Action.SALE_CANCELLED,
            entity_type="Sale",
            entity_id="123e4567-e89b-12d3-a456-426614174000",
        )
        result = str(log)
        assert "SALE_CANCELLED" in result
        assert "Sale" in result

    @pytest.mark.django_db
    def test_create_audit_log(self) -> None:
        """Creating an audit log with valid data should succeed."""
        log = AuditLog.objects.create(
            action=AuditLog.Action.PRICE_CHANGED,
            entity_type="Product",
            metadata={"old_price": "10.00", "new_price": "12.50"},
        )
        assert log.action == AuditLog.Action.PRICE_CHANGED
        assert log.entity_type == "Product"
        assert log.user is None
        assert log.entity_id is None
        assert log.metadata["old_price"] == "10.00"
