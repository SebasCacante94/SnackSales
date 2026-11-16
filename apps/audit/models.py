"""Immutable audit trail for sensitive operations.

Each AuditLog row is write-once: no update or delete code path may
ever target this model (ADR 0002). Logs record who did what, when,
and to which entity, with field-level metadata for change tracking.

Entity types use stable domain identifiers (e.g. ``accounts.user``,
``customers.client``) rather than Python class names, so the audit
trail remains readable even if the underlying model is renamed.

Each AuditLog represents a single field change: a semantic ``action``
(such as ``PRICE_CHANGED`` or ``USER_DEACTIVATED``) plus optional
``field``/``old_value``/``new_value`` columns describing one
field-level change. If an operation modifies multiple fields, multiple
AuditLog rows are created (one per field), sharing the same action,
entity, and user (BR-011 / US 67).

Values in ``old_value``/``new_value`` are deterministic string
serializations produced by ``apps.audit.services.serialize_value``;
raw Python objects are never stored. The audit service is the single
gate for creating rows; the manager here additionally rejects any bulk
UPDATE/DELETE/Bulk-create code path so immutability does not depend on
Django Admin alone.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar

from django.db import models

from apps.audit.exceptions import AuditLogWriteError
from core.models import UUIDModel

if TYPE_CHECKING:
    from apps.accounts.models import User


class AuditLogQuerySet(models.QuerySet["AuditLog"]):
    """QuerySet that rejects every bulk mutation of AuditLog rows.

    ``QuerySet.update`` and ``QuerySet.delete`` issue raw SQL and would
    otherwise bypass the instance-level ``save``/``delete`` guards; the
    bulk create/update paths are rejected too so ``log_action`` remains
    the sole writing seam (ADR 0002).
    """

    def update(self, **kwargs: Any) -> int:
        """Always raise: AuditLog rows are immutable.

        Args:
            kwargs: Ignored; the call is rejected unconditionally.

        Raises:
            AuditLogWriteError: Always.
        """
        del kwargs
        raise AuditLogWriteError("AuditLog rows are immutable and cannot be updated.")

    def delete(self) -> tuple[int, dict[str, int]]:
        """Always raise: AuditLog rows are immutable.

        Raises:
            AuditLogWriteError: Always.
        """
        raise AuditLogWriteError("AuditLog rows are immutable and cannot be deleted.")

    # These always-raise stubs intentionally narrow the signature (Any params
    # and extra kwargs) to block every bulk-mutation entry point; the
    # callers never vary the accepted types, only their refusal.
    def bulk_create(self, objs: Any, **kwargs: Any) -> list[AuditLog]:  # type: ignore[override]
        """Always raise: AuditLog rows are only created via ``log_action``.

        Args:
            objs: Ignored; the call is rejected unconditionally.
            kwargs: Ignored; the call is rejected unconditionally.

        Raises:
            AuditLogWriteError: Always.
        """
        del objs, kwargs
        raise AuditLogWriteError(
            "AuditLog rows must be created individually via log_action."
        )

    def bulk_update(self, objs: Any, fields: list[str], **kwargs: Any) -> int:  # type: ignore[override]
        """Always raise: AuditLog rows are immutable.

        Args:
            objs: Ignored; the call is rejected unconditionally.
            fields: Ignored; the call is rejected unconditionally.
            kwargs: Ignored; the call is rejected unconditionally.

        Raises:
            AuditLogWriteError: Always.
        """
        del objs, fields, kwargs
        raise AuditLogWriteError("AuditLog rows are immutable and cannot be updated.")


class AuditLogManager(models.Manager["AuditLog"]):
    """Manager returning the mutation-guarding query set (ADR 0002)."""

    def get_queryset(self) -> AuditLogQuerySet:
        """Return the query set that guards every bulk mutation path."""
        return AuditLogQuerySet(self.model, using=self._db)


class AuditLog(UUIDModel):
    """Immutable record of a sensitive operation.

    Field-level changes are one rule per row; semantic events (sale
    cancelled, price changed, ...) are carried by the ``action`` column
    and may coexist with a ``field`` describing the specific change.

    Attributes:
        user: The user who performed the action (nullable for system-initiated).
        action: Semantic action identifier (e.g. ``PRICE_CHANGED``,
            ``USER_DEACTIVATED``).
        entity_type: Stable domain identifier (e.g. ``accounts.user``,
            ``customers.client``). Not a Python class name.
        entity_id: UUID of the affected entity (nullable for global actions).
        field: Name of the modified field, or a dotted path (e.g.
            ``item.<product_id>.quantity``) when the granular entity is a
            child row. Null for entity-level CREATE/DELETE records.
        old_value: Deterministic serialization of the previous value.
        new_value: Deterministic serialization of the new value.
        created_at: Timestamp of the action.

    Notes:
        AuditLog rows are immutable at the application level. The
        ``save()`` method blocks updates on existing instances, ``delete()``
        always raises, and the custom manager rejects bulk UPDATE/DELETE
        and bulk-create paths. All writes must go through the audit service
        (``apps.audit.services.log_action``).
    """

    class Action(models.TextChoices):
        """The canonical catalog of semantic audit actions.

        This enumeration is the single authoritative source of the
        catalog and must not be extended without also updating the
        catalog-drift test (``apps.audit.tests.test_models``) and the
        spec list. Values are English (ubiquitous language, CONTEXT.md);
        labels are Spanish (user-facing).
        """

        SALE_REGISTERED = "SALE_REGISTERED", "Venta registrada"
        SALE_MODIFIED = "SALE_MODIFIED", "Venta modificada"
        SALE_CANCELLED = "SALE_CANCELLED", "Venta cancelada"
        PRICE_CHANGED = "PRICE_CHANGED", "Precio cambiado"
        PRICE_LIST_CREATED = "PRICE_LIST_CREATED", "Lista de precios creada"
        PRICE_LIST_UPDATED = "PRICE_LIST_UPDATED", "Lista de precios actualizada"
        PRICE_LIST_DEFAULT_CHANGED = (
            "PRICE_LIST_DEFAULT_CHANGED",
            "Lista predeterminada cambiada",
        )
        PRICE_LIST_DEACTIVATED = (
            "PRICE_LIST_DEACTIVATED",
            "Lista de precios desactivada",
        )
        PRICE_LIST_ACTIVATED = "PRICE_LIST_ACTIVATED", "Lista de precios reactivada"
        USER_CREATED = "USER_CREATED", "Usuario creado"
        USER_UPDATED = "USER_UPDATED", "Usuario actualizado"
        USER_DEACTIVATED = "USER_DEACTIVATED", "Usuario desactivado"
        USER_ACTIVATED = "USER_ACTIVATED", "Usuario reactivado"
        PERMISSION_CHANGED = "PERMISSION_CHANGED", "Permiso cambiado"
        CLIENT_CREATED = "CLIENT_CREATED", "Cliente creado"
        CLIENT_UPDATED = "CLIENT_UPDATED", "Cliente actualizado"
        CLIENT_DEACTIVATED = "CLIENT_DEACTIVATED", "Cliente desactivado"
        CLIENT_ACTIVATED = "CLIENT_ACTIVATED", "Cliente reactivado"
        CLIENT_PRICELIST_CHANGED = (
            "CLIENT_PRICELIST_CHANGED",
            "Lista de precios del cliente cambiada",
        )
        PRODUCT_CREATED = "PRODUCT_CREATED", "Producto creado"
        PRODUCT_UPDATED = "PRODUCT_UPDATED", "Producto actualizado"
        PRODUCT_DEACTIVATED = "PRODUCT_DEACTIVATED", "Producto desactivado"
        PRODUCT_ACTIVATED = "PRODUCT_ACTIVATED", "Producto reactivado"
        STOCK_CONTROL_ACTIVATED = (
            "STOCK_CONTROL_ACTIVATED",
            "Control de existencias activado",
        )
        STOCK_CONTROL_DEACTIVATED = (
            "STOCK_CONTROL_DEACTIVATED",
            "Control de existencias desactivado",
        )
        STOCK_ENTRY_REGISTERED = (
            "STOCK_ENTRY_REGISTERED",
            "Entrada de existencias registrada",
        )
        STOCK_LOSS_REGISTERED = "STOCK_LOSS_REGISTERED", "Merma registrada"
        STOCK_ADJUSTMENT_REGISTERED = (
            "STOCK_ADJUSTMENT_REGISTERED",
            "Ajuste de existencias registrado",
        )
        STOCK_INTEGRITY_CHECKED = (
            "STOCK_INTEGRITY_CHECKED",
            "Comprobación de integridad ejecutada",
        )
        STOCK_MINIMUM_LEVEL_CHANGED = (
            "STOCK_MINIMUM_LEVEL_CHANGED",
            "Mínimo de existencias cambiado",
        )
        COMPANY_LOGO_UPDATED = (
            "COMPANY_LOGO_UPDATED",
            "Logo de la empresa actualizado",
        )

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
    field = models.CharField(  # noqa: DJ001 - null means "entity-level event", distinct from "" and literal "false".
        max_length=200,
        null=True,
        blank=True,
        verbose_name="campo",
        help_text="Modified field name or dotted path; null for entity-level events.",
    )
    old_value = models.TextField(  # noqa: DJ001 - null means "no previous value", distinct from "" and literal "false".
        null=True,
        blank=True,
        verbose_name="valor anterior",
    )
    new_value = models.TextField(  # noqa: DJ001 - null means "no new value", distinct from "" and literal "false".
        null=True,
        blank=True,
        verbose_name="valor nuevo",
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name="fecha de creación",
    )

    objects: ClassVar[AuditLogManager] = AuditLogManager()

    class Meta:
        """Immutable audit log - no updates or deletes allowed."""

        verbose_name = "registro de auditoría"
        verbose_name_plural = "registros de auditoría"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["entity_type", "entity_id"]),
            models.Index(fields=["created_at"]),
        ]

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
