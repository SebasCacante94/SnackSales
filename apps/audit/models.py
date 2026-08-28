"""Immutable audit trail for sensitive operations.

Each AuditLog row is write-once: no update or delete code path may
ever target this model (ADR 0002). Logs record who did what, when,
and to which entity, with field-level metadata for change tracking.

Entity types use stable domain identifiers (e.g. ``accounts.user``,
``customers.client``) rather than Python class names, so the audit
trail remains readable even if the underlying model is renamed.

Each AuditLog represents a single field change. If an operation
modifies multiple fields, multiple AuditLog rows are created (one
per field), sharing the same action, entity, and user.

Metadata structure for a single field change::

    {
        "field": "price",
        "old": "10.00",
        "new": "12.50"
    }

The audit service filters out sensitive data (passwords, tokens,
secrets) before persisting.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db import models

from apps.audit.exceptions import AuditLogWriteError
from core.models import UUIDModel

if TYPE_CHECKING:
    from apps.accounts.models import User


class AuditLog(UUIDModel):
    """Immutable record of a sensitive operation.

    Attributes:
        user: The user who performed the action (nullable for system-initiated).
        action: Semantic action identifier (e.g. ``PRICE_CHANGED``,
            ``USER_DEACTIVATED``).
        entity_type: Stable domain identifier (e.g. ``accounts.user``,
            ``customers.client``). Not a Python class name.
        entity_id: UUID of the affected entity (nullable for global actions).
        metadata: JSON payload representing a single field change
            (``{"field": ..., "old": ..., "new": ...}``).
        created_at: Timestamp of the action.

    Notes:
        AuditLog rows are immutable at the application level. The
        ``save()`` method blocks updates on existing instances, and
        ``delete()`` always raises. All writes must go through the
        audit service (``apps.audit.services``).
    """

    class Action(models.TextChoices):
        """Semantic action identifiers for audit events.

        This catalog is the explicit domain contract. New actions
        must be added here and reflected in the spec before use.
        """

        PRICE_CHANGED = "PRICE_CHANGED", "Precio cambiado"
        USER_DEACTIVATED = "USER_DEACTIVATED", "Usuario desactivado"
        PERMISSION_CHANGED = "PERMISSION_CHANGED", "Permiso cambiado"
        CLIENT_CREATED = "CLIENT_CREATED", "Cliente creado"
        CLIENT_UPDATED = "CLIENT_UPDATED", "Cliente actualizado"
        CLIENT_DEACTIVATED = "CLIENT_DEACTIVATED", "Cliente desactivado"
        PRODUCT_CREATED = "PRODUCT_CREATED", "Producto creado"
        PRODUCT_UPDATED = "PRODUCT_UPDATED", "Producto actualizado"
        PRODUCT_DEACTIVATED = "PRODUCT_DEACTIVATED", "Producto desactivado"
        PRODUCT_ACTIVATED = "PRODUCT_ACTIVATED", "Producto reactivado"
        PRICE_LIST_CREATED = "PRICE_LIST_CREATED", "Lista de precios creada"
        PRICE_LIST_UPDATED = "PRICE_LIST_UPDATED", "Lista de precios actualizada"
        SALE_REGISTERED = "SALE_REGISTERED", "Venta registrada"
        SALE_MODIFIED = "SALE_MODIFIED", "Venta modificada"
        SALE_CANCELLED = "SALE_CANCELLED", "Venta cancelada"

    user: models.ForeignKey[User | None] = models.ForeignKey(
        "accounts.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="audit_logs",
        verbose_name="usuario",
    )
    action = models.CharField(
        max_length=50,
        choices=Action.choices,
        verbose_name="acción",
    )
    entity_type = models.CharField(
        max_length=100,
        verbose_name="tipo de entidad",
        help_text="Stable domain identifier, e.g. 'accounts.user'.",
    )
    entity_id = models.UUIDField(
        null=True,
        blank=True,
        verbose_name="ID de entidad",
    )
    metadata = models.JSONField(
        default=dict,
        blank=True,
        verbose_name="metadatos",
        help_text=("Single field change: {'field': ..., 'old': ..., 'new': ...}."),
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="fecha de creación",
    )

    class Meta:
        """Immutable audit log - no updates or deletes allowed."""

        verbose_name = "registro de auditoría"
        verbose_name_plural = "registros de auditoría"
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["entity_type", "entity_id"])]

    def save(self, *args: object, **kwargs: object) -> None:
        """Prevent updates and enforce entity_type on creation.

        Raises:
            AuditLogWriteError: If called on an existing instance
                or if entity_type is empty.
        """
        if not self._state.adding:
            raise AuditLogWriteError(
                "AuditLog rows are immutable and cannot be updated."
            )
        if not self.entity_type:
            raise AuditLogWriteError(
                "AuditLog.entity_type is required and cannot be empty."
            )
        super().save(*args, **kwargs)  # type: ignore[arg-type]

    def delete(self, *_args: object, **_kwargs: object) -> None:  # type: ignore[override]
        """Prevent deletion of audit log rows.

        Raises:
            AuditLogWriteError: Always, since audit logs are immutable.
        """
        raise AuditLogWriteError("AuditLog rows are immutable and cannot be deleted.")

    def __str__(self) -> str:
        """Human-readable representation of the audit event."""
        return f"{self.action} on {self.entity_type} ({self.entity_id}) by {self.user}"
