"""Tests for the audit service layer (serialization + log_action)."""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

import pytest
from django.utils import timezone as dj_timezone

from apps.accounts.tests.factories import UserFactory
from apps.audit.models import AuditLog
from apps.audit.services import log_action, serialize_value

FIXED_ENTITY_ID = UUID("123e4567-e89b-12d3-a456-426614174000")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        (True, "true"),
        (False, "false"),
        (1250, "1250"),
        (Decimal("1500"), "1500.00"),
        (Decimal("1500.00"), "1500.00"),
        (
            UUID("123e4567-e89b-12d3-a456-426614174000"),
            "123e4567-e89b-12d3-a456-426614174000",
        ),
        ("active", "active"),
        (date(2026, 9, 5), "2026-09-05"),
        (datetime(2026, 9, 5, 10, 30, tzinfo=UTC), "2026-09-05T10:30:00+00:00"),
    ],
)
def test_serialize_value_should_be_deterministic(
    value: object | None, expected: str | None
) -> None:
    """Every supported value maps to exactly one stable string."""
    assert serialize_value(value) == expected


@pytest.mark.django_db
def test_serialize_value_should_render_model_instance_as_pk() -> None:
    """Foreign-key relations serialize by primary key (stable, explicit)."""
    user = UserFactory()
    assert serialize_value(user) == str(user.pk)


def test_serialize_value_should_be_lowercase_uuid() -> None:
    """UUIDs always serialize lowercase regardless of input casing."""
    upper = UUID("123E4567-E89B-12D3-A456-426614174000")
    assert serialize_value(upper) == "123e4567-e89b-12d3-a456-426614174000"


@pytest.mark.django_db
class TestLogAction:
    """log_action creates one correctly-shaped immutable record."""

    def test_log_action_should_persist_serialized_values(self) -> None:
        """Raw values are serialized; the row stores plain text."""
        user = UserFactory()
        log = log_action(
            user=user,
            action=AuditLog.Action.CLIENT_DEACTIVATED,
            entity_type="customers.client",
            entity_id=FIXED_ENTITY_ID,
            field="is_active",
            old_value=True,
            new_value=False,
        )
        assert log.user == user
        assert log.action == AuditLog.Action.CLIENT_DEACTIVATED
        assert log.entity_type == "customers.client"
        assert log.entity_id == FIXED_ENTITY_ID
        assert log.field == "is_active"
        assert log.old_value == "true"
        assert log.new_value == "false"
        assert log.created_at is not None

    def test_log_action_should_accept_string_action_and_null_entity(self) -> None:
        """A plain string action and a null entity id are supported."""
        log = log_action(
            user=None,
            action="SYSTEM_EVENT",
            entity_type="core.system",
        )
        assert log.action == "SYSTEM_EVENT"
        assert log.user is None
        assert log.entity_id is None
        assert log.field is None
        assert log.old_value is None
        assert log.new_value is None

    def test_log_action_should_store_human_readable_choice(self) -> None:
        """The stored action value equals the enum's text value."""
        user = UserFactory()
        log = log_action(
            user=user,
            action=AuditLog.Action.SALE_REGISTERED,
            entity_type="sales.sale",
            entity_id=FIXED_ENTITY_ID,
        )
        refreshed = AuditLog.objects.get(pk=log.pk)
        assert refreshed.action == AuditLog.Action.SALE_REGISTERED
        assert refreshed.get_action_display() == "Venta registrada"

    def test_log_action_should_never_be_editable_after_creation(self) -> None:
        """Rows produced by log_action are immutable (write-once)."""
        user = UserFactory()
        log = log_action(
            user=user,
            action=AuditLog.Action.USER_DEACTIVATED,
            entity_type="accounts.user",
            entity_id=user.pk,
        )
        from apps.audit.exceptions import AuditLogWriteError

        log.field = "is_active"
        with pytest.raises(AuditLogWriteError):
            log.save()

    def test_log_action_should_accept_timezone_aware_datetime(self) -> None:
        """Datetimes serialize with their tz offset deterministically."""
        aware = dj_timezone.make_aware(datetime(2026, 9, 5, 10, 30), timezone=UTC)
        encoded = serialize_value(aware)
        decoded = datetime.fromisoformat(encoded or "")
        assert decoded == aware
