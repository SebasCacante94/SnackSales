"""Application-layer services for the audit domain.

AuditLog rows are write-once from the application layer (ADR 0002).
``log_action`` is the single gate through which audit records are
created: it centralizes the deterministic serialization of
``old_value``/``new_value`` so every record stores plain, stable text
(UUIDs, Decimals, booleans, dates and model relations all map to a
canonical string). The service itself contains no business rules - it
records what the calling domain service already decided.

Domain services decide which semantic action applies and call this
function inside the same transaction that performs the audited write:
a rollback of the business operation rolls the AuditLog row back too,
and a failure to record the audit row aborts the operation, so a
sensitive operation can never commit without its audit trail.

Serialization is strict: only the types listed in ``serialize_value``
are accepted. An unknown type raises ``TypeError`` so the transaction
rolls back rather than recording an ambiguous value.
"""

from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal
from uuid import UUID

from apps.accounts.models import User
from apps.audit.models import AuditLog


class AuditSerializationError(TypeError):
    """Raised when a value cannot be deterministically serialized for AuditLog."""

    pass


def serialize_value(value: object | None) -> str | None:
    """Serialize a value to a deterministic, stable audit string.

    Every serialization maps to exactly one string so old/new values
    recorded at different times compare cleanly and reconstruct "before
    and after" for a field (FR-023). Model instances serialize by their
    primary key, which keeps ForeignKey changes explicit and stable even
    if the referenced row is later renamed.

    Unsupported types raise ``AuditSerializationError`` so the calling
    transaction rolls back instead of persisting a potentially ambiguous
    string representation.

    Args:
        value: The raw Python value captured before/after a change.

    Returns:
        The canonical text form, or ``None`` for the null value.

    Raises:
        AuditSerializationError: If ``value`` is not a supported type.
    """
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, UUID):
        return str(value).lower()
    if isinstance(value, Decimal):
        return f"{value:.2f}"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, (date, datetime, time)):
        return value.isoformat()
    if isinstance(value, str):
        return value
    pk = getattr(value, "pk", None)
    if pk is not None:
        return str(pk)
    raise AuditSerializationError(
        f"Unsupported type for audit serialization: {type(value).__name__}. "
        "Only None, bool, UUID, Decimal, int, date, datetime, time, str, "
        "and model instances (with a pk) are supported."
    )


def log_action(
    *,
    user: User | None,
    action: AuditLog.Action | str,
    entity_type: str,
    entity_id: UUID | None = None,
    field: str | None = None,
    old_value: object | None = None,
    new_value: object | None = None,
) -> AuditLog:
    """Create a single immutable AuditLog record.

    This is the normal entry point for every auditable operation in the
    system. The caller supplies the semantic ``action`` (a value from the
    canonical ``AuditLog.Action`` catalog), the affected entity, and -
    when representing a field-level change - the field name and the
    before/after values. Raw values are serialized deterministically by
    ``serialize_value`` before persisting.

    Args:
        user: The actor who performed the operation (None for
            system-initiated actions, e.g. bootstrap fixtures).
        action: The semantic action identifier.
        entity_type: Stable domain identifier of the affected entity,
            e.g. ``customers.client``.
        entity_id: UUID of the affected entity.
        field: The modified field name or dotted path; None for
            entity-level CREATE/DELETE records.
        old_value: Raw previous value of the field (serialized here).
        new_value: Raw new value of the field (serialized here).

    Returns:
        The newly created, already-persisted AuditLog row.
    """
    action_value = action.value if isinstance(action, AuditLog.Action) else action
    return AuditLog.objects.create(
        user=user,
        action=action_value,
        entity_type=entity_type,
        entity_id=entity_id,
        field=field,
        old_value=serialize_value(old_value),
        new_value=serialize_value(new_value),
    )
