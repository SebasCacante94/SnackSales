"""Inventory domain models for SnackSales.

Central per-product stock control (ADR 0016, approved 2026-10): a physical
balance per Product (``StockLevel``) backed by an immutable movement ledger
(``StockMovement``) whose deltas always sum to the balance. The ledger is
the source of truth; the balance is a cached sum that must always agree
with it.

``StockMovement`` is write-once, mirroring ``AuditLog``'s discipline
(ADR 0002): no update or delete code path may ever target it. Every
movement stores its resulting balance and a monotonic per-product
``seq``, so the ledger is a verifiable chain - any row can be re-derived
from its predecessor, which is what makes corruption detectable instead
of merely suspected.

Deltas carry the sign of the *physical* change (positive = entry,
negative = exit), never the sign of the business event, so the balance
formula stays a plain sum with no per-kind case analysis and a reader of
the ledger sees the direction goods moved. The nine kinds form a closed
vocabulary future features must extend deliberately, never reinterpret.

The database enforces the invariants that must hold regardless of code
path: a non-negative balance, the dictated sign per kind, a ``sale``
reference storable only on the compatible kinds, the cancellation's single
restitution per Sale and Product, and the ``(operation_id, product)``
uniqueness that backs batch idempotency.
"""

from __future__ import annotations

from typing import Any, ClassVar

from django.db import models

from apps.inventory.exceptions import StockMovementWriteError
from core.models import UUIDModel


class StockMovementKind(models.TextChoices):
    """The nine closed movement kinds, each with the physical sign.

    ``sale``, ``sale_return``, ``sale_cancellation``, ``receipt`` and
    ``loss`` fix their direction (database-enforced); ``sale_modification``
    and ``correction`` carry either sign; ``initial`` and
    ``count_adjustment`` also allow zero, because "counted and matched"
    is information. Declared at module level so the constraint sets below
    have one source of truth; re-exported as ``StockMovement.Kind``.
    """

    SALE = "sale", "Venta"
    SALE_MODIFICATION = "sale_modification", "Modificación de venta"
    SALE_CANCELLATION = "sale_cancellation", "Anulación de venta"
    SALE_RETURN = "sale_return", "Devolución de venta"
    RECEIPT = "receipt", "Entrada física"
    LOSS = "loss", "Merma"
    CORRECTION = "correction", "Corrección"
    INITIAL = "initial", "Conteo inicial"
    COUNT_ADJUSTMENT = "count_adjustment", "Ajuste por conteo"


#: Kinds whose delta is dictated negative: merchandise physically leaving.
NEGATIVE_DELTA_KINDS = frozenset(
    {
        StockMovementKind.SALE,
        StockMovementKind.LOSS,
    }
)

#: Kinds whose delta is dictated positive: merchandise physically entering.
POSITIVE_DELTA_KINDS = frozenset(
    {
        StockMovementKind.SALE_RETURN,
        StockMovementKind.SALE_CANCELLATION,
        StockMovementKind.RECEIPT,
    }
)

#: Kinds that may carry a ``sale`` reference. On ``sale``, ``sale_modification``,
#: ``sale_cancellation`` and ``sale_return`` the reference is lifecycle
#: participation (and the pending-deduction formula is scoped to exactly those
#: four by name); on ``receipt`` it is a *commercial origin* reference (a
#: prior-generation return), which must never leak into that arithmetic.
SALE_REFERENCE_KINDS = frozenset(
    {
        StockMovementKind.SALE,
        StockMovementKind.SALE_MODIFICATION,
        StockMovementKind.SALE_CANCELLATION,
        StockMovementKind.SALE_RETURN,
        StockMovementKind.RECEIPT,
    }
)

#: Kinds the pending-deduction formula sums, scoped **by name** (ADR 0016).
#: The set is ``SALE_REFERENCE_KINDS`` minus ``receipt`` on purpose: a
#: ``receipt`` row may carry a ``sale`` reference as the *commercial origin*
#: of merchandise re-entering stock, and letting it into this arithmetic
#: would let a physical entry claim that a Sale's merchandise left again.
#: A cancellation is lifecycle participation for the same reason (ADR 0021):
#: once its generation closes, the restitution reduces ``prior_deduction``,
#: so the linked entry cannot re-enter units that already came back.
#: Any future kind that may carry a ``sale`` FK must be classified into one
#: set or the other deliberately, never added to the enum and trusted.
PENDING_DEDUCTION_KINDS = SALE_REFERENCE_KINDS - {StockMovementKind.RECEIPT}


class EntryOrigin(models.TextChoices):
    """Where physically entering merchandise comes from (``register_entry``).

    The entry service refuses an unlabelled origin, so no ``receipt`` row
    ever enters the ledger anonymous and unexplainable. ``GENERAL`` is a
    plain arrival of merchandise; ``SALE_RETURN`` is the commercial
    origin of merchandise coming back from a Sale, persisted as the
    movement's ``sale`` reference rather than as a column of its own.

    It is a service input vocabulary, declared here with the domain's
    other closed vocabularies so the service and its callers share one
    source of truth.
    """

    GENERAL = "general", "Entrada general"
    SALE_RETURN = "sale_return", "Devolución de venta"


#: Name of the ``(operation_id, product)`` uniqueness constraint. Declared
#: at module level so the counting services can recognize the exact
#: violation - by SQLSTATE 23505 **and** this name - instead of treating
#: every ``IntegrityError`` as a replay.
UNIQUE_OPERATION_PRODUCT_CONSTRAINT = "unique_stock_movement_operation_product"


class CountOutcome(models.TextChoices):
    """How each submitted row of a stock count came back (BR-032).

    A recount - individually or as part of a batch - is always
    *classified*, never surfaced as a crash: ``APPLIED`` the count was
    recorded, ``ALREADY_APPLIED`` the very same operation was already
    recorded for that Product (an idempotent replay), ``CONFLICT`` the
    operation already exists but the submitted content differs, and
    ``ERROR`` the row could not be processed for any other reason
    (validation, frozen control, permission on the actor, ...).

    It is a service result vocabulary, declared here with the domain's
    other closed vocabularies so the services and their callers share one
    source of truth.
    """

    APPLIED = "applied", "Aplicado"
    ALREADY_APPLIED = "already_applied", "Ya aplicado"
    CONFLICT = "conflict", "Conflicto"
    ERROR = "error", "Error"


class ConsistencyVerdict(models.TextChoices):
    """Verdict of the stock consistency check over one Product (ticket 08).

    Four outcomes, ordered by severity in the way the services judge
    them: ``CONSISTENT`` the balance equals the sum of the deltas and
    every stored resulting balance follows its predecessor;
    ``BALANCE_DIVERGENCE`` the chain is coherent but the cached balance
    disagrees with the ledger, which is the one *repairable* case because
    the movement chain is the truth; ``CHAIN_CORRUPTION`` a stored
    resulting balance no longer follows predecessor plus delta, so the
    ledger disagrees with itself and has no trustworthy truth to
    recompute from; ``ORPHAN_MOVEMENTS`` a movement whose balance or
    control generation cannot be reconciled with the Product's balance
    row at all. The last two are incidents: they refuse repair with a
    typed domain error and are never repaired automatically.

    It is a service result vocabulary, declared here with the domain's
    other closed vocabularies so the services and their callers share one
    source of truth.
    """

    CONSISTENT = "consistent", "Coherente"
    BALANCE_DIVERGENCE = "balance_divergence", "Saldo divergente"
    CHAIN_CORRUPTION = "chain_corruption", "Cadena corrupta"
    ORPHAN_MOVEMENTS = "orphan_movements", "Movimientos huérfanos"


class StockLevel(UUIDModel):
    """Physical balance of a Product while its stock control is active.

    One row per controlled Product (one-to-one). Deactivation freezes the
    row - it is never deleted, so the balance and the movement history
    survive every control generation (BR-028).

    Attributes:
        product: The controlled Product (never deleted: PROTECT).
        quantity: Current balance in whole units, never negative. It must
            always equal the sum of the movement deltas.
        min_level: Minimum stock level configured for the business
            (FR-034): the threshold ``stock_state`` classifies against,
            set only while control is active and preserved by the control
            cycle - deactivation freezes the row it lives on and a
            reactivation reuses it (ADR 0016, amended 2026-11).
        control_generation: Number of activations of this Product's
            control; starts at 1 and increments on every reactivation.
        is_active: Whether stock control is currently active. ``False``
            freezes the balance and suspends all movement writing.
    """

    product = models.OneToOneField(
        "products.Product",
        on_delete=models.PROTECT,
        related_name="stock_level",
        verbose_name="producto",
    )
    quantity = models.IntegerField(
        "saldo",
        default=0,
        help_text=(
            "Saldo físico en unidades enteras; siempre igual a la suma de los deltas."
        ),
    )
    min_level = models.IntegerField(
        "nivel mínimo",
        default=0,
        help_text="Nivel mínimo deseado; informativo por ahora, sin reglas asociadas.",
    )
    control_generation = models.PositiveIntegerField(
        "generación de control",
        default=1,
        help_text="Cuenta las activaciones del control; comienza en 1.",
    )
    is_active = models.BooleanField(
        "control activo",
        default=True,
        help_text="Al desactivarse el saldo queda congelado; la fila nunca se borra.",
    )

    class Meta:
        """Metadata for the StockLevel model.

        The checks encode the physical invariants a balance must satisfy
        whatever the code path: never negative units, a minimum level with
        the same floor, and a generation counted from 1.
        """

        verbose_name = "saldo de existencias"
        verbose_name_plural = "saldos de existencias"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(quantity__gte=0),
                name="stock_level_quantity_non_negative",
            ),
            models.CheckConstraint(
                condition=models.Q(min_level__gte=0),
                name="stock_level_min_level_non_negative",
            ),
            models.CheckConstraint(
                condition=models.Q(control_generation__gte=1),
                name="stock_level_control_generation_positive",
            ),
        ]

    def __str__(self) -> str:
        """Return a readable representation of the balance."""
        state = "activo" if self.is_active else "congelado"
        return f"Existencias de {self.product_id}: {self.quantity} ({state})"


class StockMovementQuerySet(models.QuerySet["StockMovement"]):
    """QuerySet that rejects every bulk mutation of movement rows.

    ``QuerySet.update`` and ``QuerySet.delete`` issue raw SQL and would
    otherwise bypass the instance-level ``save``/``delete`` guards; the
    bulk create/update paths are rejected too, so appending through the
    inventory services stays the ledger's only writing seam (ADR 0016,
    mirroring ``AuditLog``'s discipline of ADR 0002).
    """

    def update(self, **kwargs: Any) -> int:
        """Always raise: stock movements are immutable.

        Args:
            kwargs: Ignored; the call is rejected unconditionally.

        Raises:
            StockMovementWriteError: Always.
        """
        del kwargs
        raise StockMovementWriteError(
            "Stock movements are immutable and cannot be updated."
        )

    def delete(self) -> tuple[int, dict[str, int]]:
        """Always raise: stock movements are immutable.

        Raises:
            StockMovementWriteError: Always.
        """
        raise StockMovementWriteError(
            "Stock movements are immutable and cannot be deleted."
        )

    # These always-raise stubs intentionally narrow the signature (Any params
    # and extra kwargs) to block every bulk-mutation entry point; the
    # callers never vary the accepted types, only their refusal.
    def bulk_create(self, objs: Any, **kwargs: Any) -> list[StockMovement]:  # type: ignore[override]
        """Always raise: movements are appended one at a time.

        Args:
            objs: Ignored; the call is rejected unconditionally.
            kwargs: Ignored; the call is rejected unconditionally.

        Raises:
            StockMovementWriteError: Always.
        """
        del objs, kwargs
        raise StockMovementWriteError(
            "Stock movements must be created individually by the inventory services."
        )

    def bulk_update(self, objs: Any, fields: list[str], **kwargs: Any) -> int:  # type: ignore[override]
        """Always raise: stock movements are immutable.

        Args:
            objs: Ignored; the call is rejected unconditionally.
            fields: Ignored; the call is rejected unconditionally.
            kwargs: Ignored; the call is rejected unconditionally.

        Raises:
            StockMovementWriteError: Always.
        """
        del objs, fields, kwargs
        raise StockMovementWriteError(
            "Stock movements are immutable and cannot be updated."
        )


class StockMovementManager(models.Manager["StockMovement"]):
    """Manager returning the mutation-guarding query set (ADR 0016)."""

    def get_queryset(self) -> StockMovementQuerySet:
        """Return the query set that guards every bulk mutation path."""
        return StockMovementQuerySet(self.model, using=self._db)


class StockMovement(UUIDModel):
    """Immutable entry of the stock ledger.

    Every physical change is recorded exactly once, with its physical
    sign, the resulting balance, the per-product sequence and the control
    generation it belongs to. Insert-only: never edited, never deleted.

    Attributes:
        product: The Product whose stock moved (never deleted: PROTECT).
        kind: One of the nine closed movement kinds.
        delta: Signed change with the physical sign (positive = entry).
        balance_after: The product's resulting balance after this
            movement - what makes the chain re-derivable.
        seq: Monotonic per-product sequence, counted from 1.
        control_generation: The control generation this movement belongs
            to; movements never cross generations.
        sale: Optional Sale the movement participates in, or - on a
            ``receipt`` - the commercial origin of merchandise returned
            from a prior-generation Sale. Only storable on the compatible
            kinds (database-enforced).
        operation_id: Batch idempotency tag; ``(operation_id, product)``
            is unique so replaying a batch row never double-applies.
        actor: The User who performed the operation. Optional at the
            schema level only: the services make it mandatory for every
            manual write.
        note: Optional free-text note (mandatory for sale-linked entries).
        created_at: Timestamp of the movement.
    """

    #: The closed kind vocabulary, declared at module level as
    #: ``StockMovementKind`` so the constraint sets single-source it;
    #: nested here under the name callers use (``StockMovement.Kind``).
    Kind = StockMovementKind

    product = models.ForeignKey(
        "products.Product",
        on_delete=models.PROTECT,
        related_name="stock_movements",
        verbose_name="producto",
    )
    kind = models.CharField(
        "tipo",
        max_length=30,
        choices=StockMovementKind.choices,
    )
    delta = models.IntegerField(
        "delta",
        help_text="Cambio físico con su signo: positivo = entrada, negativo = salida.",
    )
    balance_after = models.IntegerField(
        "saldo resultante",
        help_text="Saldo del producto después de este movimiento.",
    )
    seq = models.PositiveIntegerField(
        "secuencia",
        help_text="Secuencia monotónica por producto, desde 1.",
    )
    control_generation = models.PositiveIntegerField(
        "generación de control",
        help_text="Generación de control a la que pertenece el movimiento.",
    )
    sale = models.ForeignKey(
        "sales.Sale",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="stock_movements",
        verbose_name="venta",
    )
    operation_id = models.UUIDField(
        "ID de operación",
        null=True,
        blank=True,
        help_text="Marca de idempotencia de lote; única por producto.",
    )
    actor = models.ForeignKey(
        "accounts.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="stock_movements",
        verbose_name="autor",
    )
    note = models.TextField(
        "nota",
        blank=True,
        default="",
    )
    created_at = models.DateTimeField(
        "fecha de creación",
        auto_now_add=True,
    )

    objects: ClassVar[StockMovementManager] = StockMovementManager()

    class Meta:
        """Metadata for the StockMovement model.

        The checks make the ledger's discipline a database guarantee, not
        a service convention: dictated signs per kind, a ``sale`` reference
        only on the kinds that can carry one, a cancellation that always
        names its Sale and can never restitute the same Product twice, a
        non-negative resulting balance and chain fields counted from 1. The
        ``(operation_id, product)`` uniqueness backs batch idempotency;
        plain (non-batch) movements carry a null ``operation_id``, which
        PostgreSQL never treats as a duplicate.
        """

        verbose_name = "movimiento de existencias"
        verbose_name_plural = "movimientos de existencias"
        ordering = ["created_at"]
        indexes = [
            models.Index(fields=["product", "seq"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["operation_id", "product"],
                name=UNIQUE_OPERATION_PRODUCT_CONSTRAINT,
            ),
            models.CheckConstraint(
                condition=~models.Q(kind__in=NEGATIVE_DELTA_KINDS)
                | models.Q(delta__lt=0),
                name="stock_movement_negative_kind_delta",
            ),
            models.CheckConstraint(
                condition=~models.Q(kind__in=POSITIVE_DELTA_KINDS)
                | models.Q(delta__gt=0),
                name="stock_movement_positive_kind_delta",
            ),
            models.CheckConstraint(
                condition=models.Q(sale__isnull=True)
                | models.Q(kind__in=SALE_REFERENCE_KINDS),
                name="stock_movement_sale_reference_kind",
            ),
            models.CheckConstraint(
                condition=~models.Q(kind=StockMovementKind.SALE_CANCELLATION)
                | models.Q(sale__isnull=False),
                name="stock_movement_cancellation_requires_sale",
            ),
            models.UniqueConstraint(
                fields=["sale", "product"],
                condition=models.Q(kind=StockMovementKind.SALE_CANCELLATION),
                name="unique_stock_movement_sale_cancellation",
            ),
            models.CheckConstraint(
                condition=models.Q(balance_after__gte=0),
                name="stock_movement_balance_after_non_negative",
            ),
            models.CheckConstraint(
                condition=models.Q(seq__gte=1),
                name="stock_movement_seq_positive",
            ),
            models.CheckConstraint(
                condition=models.Q(control_generation__gte=1),
                name="stock_movement_control_generation_positive",
            ),
        ]

    def save(self, *args: object, **kwargs: object) -> None:
        """Append only: reject any attempt to edit a recorded movement.

        Raises:
            StockMovementWriteError: If called on an instance that
                already exists - the ledger records, it never rewrites.
        """
        if not self._state.adding:
            raise StockMovementWriteError(
                "Stock movements are immutable and cannot be updated."
            )
        super().save(*args, **kwargs)  # type: ignore[arg-type]

    def delete(self, *_args: object, **_kwargs: object) -> None:  # type: ignore[override]
        """Reject the deletion of a recorded movement.

        Raises:
            StockMovementWriteError: Always, the ledger is append-only.
        """
        raise StockMovementWriteError(
            "Stock movements are immutable and cannot be deleted."
        )

    def __str__(self) -> str:
        """Return a readable representation of the movement."""
        return f"{self.get_kind_display()} ({self.delta:+d}) #{self.seq}"
