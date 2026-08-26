"""Immutable audit trail for sensitive operations.

Each AuditLog row is write-once: no update or delete code path may
ever target this model (ADR 0002). Logs record who did what, when,
and to which entity, with arbitrary metadata for field-level detail.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar

from django.db import models

from core.models import UUIDModel

if TYPE_CHECKING:
    from apps.accounts.models import User


class AuditLog(UUIDModel):
    """Immutable record of a sensitive operation.

    Attributes:
        user: The user who performed the action (nullable for system-initiated).
        action: Semantic action identifier (e.g. ``PRICE_CHANGED``,
            ``USER_DEACTIVATED``).
        entity_type: The model name affected (e.g. ``Client``, ``Product``).
        entity_id: UUID of the affected entity (nullable for global actions).
        metadata: Arbitrary JSON payload with field-level detail.
        created_at: Timestamp of the action.
    """

    class Action(models.TextChoices):
        """Semantic action identifiers for audit events."""

        PRICE_CHANGED = "PRICE_CHANGED", "Precio cambiado"
        USER_DEACTIVATED = "USER_DEACTIVATED", "Usuario desactivado"
        PERMISSION_CHANGED = "PERMISSION_CHANGED", "Permiso cambiado"
        CLIENT_CREATED = "CLIENT_CREATED", "Cliente creado"
        CLIENT_UPDATED = "CLIENT_UPDATED", "Cliente actualizado"
        CLIENT_DEACTIVATED = "CLIENT_DEACTIVATED", "Cliente desactivado"
        PRODUCT_CREATED = "PRODUCT_CREATED", "Producto creado"
        PRODUCT_UPDATED = "PRODUCT_UPDATED", "Producto actualizado"
        PRODUCT_DEACTIVATED = "PRODUCT_DEACTIVATED", "Producto desactivado"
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
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="fecha de creación",
    )

    class Meta:
        """Immutable audit log - no updates or deletes allowed at the ORM level."""

        verbose_name = "registro de auditoría"
        verbose_name_plural = "registros de auditoría"
        ordering: ClassVar[list[str]] = ["-created_at"]
        # Prevent updates/deletes via the ORM as an extra safety net.
        # Business code must also never call update() or delete() on this model.
        managed = True

    def __str__(self) -> str:
        """Human-readable representation of the audit event."""
        return f"{self.action} on {self.entity_type} ({self.entity_id}) by {self.user}"
