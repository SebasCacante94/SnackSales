"""Sales domain models for SnackSales.

A Sale is the core business object: a Vendor registers a sale to a Client,
resolves prices, and atomically generates a Receipt as proof of the
transaction.

The Receipt is the business's accounting source of truth, so every
identifying value it displays is frozen on the Sale / SaleItem when the row
is created and never refreshed afterwards (ADR 0010). The original foreign
keys are kept: the snapshot is what the receipt *displays*, the foreign key
is what the system *relates*.
"""

from datetime import timedelta

from django.db import models
from django.utils import timezone

from core.models import UUIDModel

#: Upper bound on a single line's quantity. A floor of 1 is a data-integrity
#: invariant and is enforced by a database CheckConstraint; 999 is a business
#: rule and is enforced by ``apps.sales.services`` (deliberate asymmetry: 0 is
#: corruption, 999 is a decision).
MAX_ITEM_QUANTITY = 999

#: How long an attempt's claim lasts before recovery may take it over. The
#: lease is static and never renewed (ADR 0017): it is a takeover threshold,
#: not a liveness proof - the row lock is what actually serializes writers.
CONFIRMATION_ATTEMPT_LEASE = timedelta(minutes=5)

#: How long an acknowledged, confirmed attempt is kept before cleanup. The
#: acknowledgment is the terminal event the Vendor performed after seeing the
#: receipt; the operational row exists only for recovery, so 90 days is long
#: enough to reconstruct an outcome and short enough to bound growth.
CONFIRMATION_ATTEMPT_ACKNOWLEDGED_RETENTION = timedelta(days=90)

#: How long a failed attempt is kept after resolution. One year is expressed
#: as 365 days on purpose: the retention window is a fixed operational policy,
#: not a calendar anniversary, so a leap year does not move the deadline.
CONFIRMATION_ATTEMPT_FAILED_RETENTION = timedelta(days=365)


class Sale(UUIDModel):
    """A sale transaction between a Vendor and a Client.

    Attributes:
        client: The client receiving the sale. Immutable after registration.
        vendor: The vendor who registered the sale.
        status: Current lifecycle state (active, modified, cancelled).
        total: Computed total of all sale items, in whole COP.
        version: Optimistic-concurrency counter, incremented only on a real
            change. The editing screen sends the version it read so a stale
            save is rejected instead of silently overwriting someone else.
        idempotency_key: Client-generated key identifying one confirmation
            attempt, so a repeated submit returns the already-created Sale
            instead of registering a second one.
        payment_method: How the sale was paid. Only ``cash`` exists in the
            MVP; the enum exists so adding a method later is a data change,
            not a schema redesign.
        cancel_reason / cancel_notes: Why the sale was cancelled. ``notes``
            is required when ``cancel_reason`` is ``otro``.
        client_* / vendor_full_name: Frozen copies of the identifying data the
            Receipt displays (ADR 0010). Never refreshed.
        created_at: Timestamp when the sale was registered.
        updated_at: Timestamp of the last accepted technical update - a real
            modification or the first cancellation. A no-op leaves it
            untouched. It is not the semantic audit date; ``AuditLog`` records
            who changed what and when. The sale services are the write
            boundary and include this field only on a real change.
    """

    class Status(models.TextChoices):
        """Lifecycle states for a Sale."""

        ACTIVE = "active", "Activa"
        MODIFIED = "modified", "Modificada"
        CANCELLED = "cancelled", "Cancelada"

    class PaymentMethod(models.TextChoices):
        """How a Sale was paid.

        BR-001: payment is always immediate, and the only instrument in the
        MVP is cash. A second member is added when the business confirms the
        need, not in advance.
        """

        CASH = "cash", "Efectivo"

    class CancellationReason(models.TextChoices):
        """Why a Sale was moved to ``cancelled``.

        A closed vocabulary, because a cancellation that cannot be explained
        is not auditable. ``OTHER`` additionally requires ``cancel_notes``.
        """

        ERROR_AL_REGISTRAR = "error_al_registrar", "Error al registrar"
        VENTA_DUPLICADA = "venta_duplicada", "Venta duplicada"
        CLIENTE_RECHAZO = "cliente_rechazo", "Cliente rechazó el pedido"
        OTHER = "otro", "Otro"

    client = models.ForeignKey(
        "customers.Client",
        on_delete=models.PROTECT,
        related_name="sales",
        verbose_name="cliente",
    )
    vendor = models.ForeignKey(
        "accounts.User",
        on_delete=models.PROTECT,
        related_name="sales",
        verbose_name="vendedor",
    )
    status = models.CharField(
        "estado",
        max_length=10,
        choices=Status.choices,
        default=Status.ACTIVE,
    )
    total = models.PositiveIntegerField(
        "total",
        default=0,
        help_text="Total de la venta en pesos enteros (COP).",
    )
    version = models.PositiveIntegerField(
        "versión",
        default=1,
        help_text="Se incrementa solo ante un cambio real de la venta.",
    )
    idempotency_key = models.CharField(
        "clave de idempotencia",
        max_length=64,
        null=True,
        blank=True,
        unique=True,
        help_text="Clave del intento de confirmación; única en la base de datos.",
    )
    payment_method = models.CharField(
        "forma de pago",
        max_length=20,
        choices=PaymentMethod.choices,
        default=PaymentMethod.CASH,
    )
    cancel_reason = models.CharField(
        "motivo de anulación",
        max_length=30,
        choices=CancellationReason.choices,
        blank=True,
        default="",
        help_text="Vacío mientras la venta no esté anulada.",
    )
    cancel_notes = models.TextField(
        "notas de anulación",
        blank=True,
        default="",
        help_text="Obligatoria cuando el motivo es «otro».",
    )
    client_business_name = models.CharField(
        "nombre comercial del cliente (histórico)",
        max_length=200,
        blank=True,
        default="",
    )
    client_full_name = models.CharField(
        "nombre del contacto del cliente (histórico)",
        max_length=500,
        blank=True,
        default="",
    )
    client_nit = models.CharField(
        "NIT del cliente (histórico)",
        max_length=30,
        blank=True,
        default="",
    )
    client_address = models.TextField(
        "dirección del cliente (histórica)",
        blank=True,
        default="",
    )
    client_department = models.CharField(
        "departamento del cliente (histórico)",
        max_length=100,
        blank=True,
        default="",
    )
    client_municipality = models.CharField(
        "municipio del cliente (histórico)",
        max_length=100,
        blank=True,
        default="",
    )
    client_phone = models.CharField(
        "teléfono del cliente (histórico)",
        max_length=30,
        blank=True,
        default="",
    )
    vendor_full_name = models.CharField(
        "nombre del vendedor (histórico)",
        max_length=320,
        blank=True,
        default="",
    )
    created_at = models.DateTimeField(
        "fecha de creación",
        auto_now_add=True,
    )
    updated_at = models.DateTimeField(
        "fecha de actualización",
        auto_now=True,
    )

    class Meta:
        """Metadata for the Sale model."""

        verbose_name = "venta"
        verbose_name_plural = "ventas"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["created_at"]),
            models.Index(fields=["vendor", "created_at"]),
            models.Index(fields=["client", "created_at"]),
        ]
        constraints = [
            # Target of the composite foreign key that binds a confirmed
            # attempt to its Sale's actor and key (ADR 0017). PostgreSQL
            # requires the referenced columns to be uniquely constrained; the
            # primary key already makes this trivially unique, but the
            # constraint is what the FK can name.
            models.UniqueConstraint(
                fields=["id", "vendor", "idempotency_key"],
                name="unique_sale_id_vendor_idempotency_key",
            ),
        ]

    def __str__(self) -> str:
        """Return a human-readable sale identifier."""
        return f"Venta #{self.pk}"


class SaleItem(UUIDModel):
    """A single line item within a Sale.

    Attributes:
        sale: The parent sale.
        product: The product sold.
        quantity: Number of units sold, between 1 and ``MAX_ITEM_QUANTITY``.
        unit_price: Price per unit in whole COP, frozen at the moment the
            line was created (BR-005) and never recalculated.
        subtotal: ``quantity * unit_price``, in whole COP.
        product_name / product_code: Frozen copy of the Product's identifying
            data, taken when the line is created (ADR 0010). Never refreshed.
    """

    sale = models.ForeignKey(
        Sale,
        on_delete=models.CASCADE,
        related_name="items",
        verbose_name="venta",
    )
    product = models.ForeignKey(
        "products.Product",
        on_delete=models.PROTECT,
        related_name="sale_items",
        verbose_name="producto",
    )
    quantity = models.PositiveIntegerField(
        "cantidad",
    )
    unit_price = models.PositiveIntegerField(
        "precio unitario",
        help_text="Precio congelado en pesos enteros al momento de crear la línea.",
    )
    subtotal = models.PositiveIntegerField(
        "subtotal",
    )
    product_name = models.CharField(
        "nombre del producto (histórico)",
        max_length=200,
        blank=True,
        default="",
    )
    product_code = models.CharField(
        "código del producto (histórico)",
        max_length=50,
        blank=True,
        default="",
    )

    class Meta:
        """Metadata for the SaleItem model.

        A Product may appear at most once per Sale (a vendor adds a line per
        product, never two). The unique ``(sale, product)`` constraint is the
        database-level guard for that invariant. The quantity check keeps a
        line item meaningful: a sale line always has at least one unit. There
        is deliberately no upper-bound check - ``MAX_ITEM_QUANTITY`` is a
        business rule owned by the service, not a data-integrity constraint.
        """

        verbose_name = "ítem de venta"
        verbose_name_plural = "ítems de venta"
        constraints = [
            models.UniqueConstraint(
                fields=["sale", "product"],
                name="unique_sale_product",
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gte=1),
                name="sale_item_quantity_positive",
            ),
        ]

    def __str__(self) -> str:
        """Return a readable representation of the sale item."""
        return f"{self.product} x{self.quantity}"


class Receipt(UUIDModel):
    """An internally-generated receipt for a completed Sale.

    Generated atomically in the same transaction that confirms the Sale.
    The receipt number carries the ``YYYY-NNNNN`` format (user story 36):
    the four-digit year followed by a zero-padded, per-year sequential
    number that is never reused, even if the Sale is later cancelled.

    The Receipt persists only its immutable *identity* - the number and the
    moment it was issued. The document itself is rendered at read time from
    the frozen data on the Sale and its SaleItems (ADR 0010); an earlier
    design stored pre-rendered HTML in a ``html_content`` column, which no
    view ever read and which froze the presentation along with the data.

    Attributes:
        sale: The sale this receipt documents (one-to-one).
        number: Sequential receipt number in ``YYYY-NNNNN`` format.
        generated_at: Timestamp of receipt generation.
    """

    sale = models.OneToOneField(
        Sale,
        on_delete=models.CASCADE,
        related_name="receipt",
        verbose_name="venta",
    )
    number = models.CharField(
        "número",
        max_length=10,
        help_text="Formato AAAA-NNNNN (año - secuencial del año).",
    )
    generated_at = models.DateTimeField(
        "fecha de generación",
        auto_now_add=True,
    )

    class Meta:
        """Metadata for the Receipt model."""

        verbose_name = "recibo"
        verbose_name_plural = "recibos"
        ordering = ["-generated_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["number"],
                name="unique_receipt_number",
            )
        ]

    def __str__(self) -> str:
        """Return a human-readable receipt identifier."""
        return f"Recibo #{self.number}"


class SaleConfirmationAttempt(UUIDModel):
    """Operational record of one sale-confirmation attempt (ADR 0017).

    The attempt is the mutex of a confirmation: it identifies the actor and
    the idempotency key, survives the session, and lets an uncertain outcome
    be resolved later without duplicating a Sale. It is deliberately *not* a
    draft Sale - it stores no client, lines, quantities, prices or totals and
    can never resume or edit a Sale.

    The row moves ``pending`` -> ``confirmed`` (with the Sale it produced) or
    ``pending`` -> ``failed`` (when the confirmation was definitively
    rejected or its lease was taken over). A ``confirmed`` attempt keeps the
    Sale for recovery; ``failed`` keeps the key reserved only while the row
    exists. The state/sale and state/resolution rules are one
    ``CheckConstraint`` each, expressed as OR alternatives instead of a
    conjunction, because every legal state narrows the same pair of columns.

    Attributes:
        actor: The User who started the confirmation.
        idempotency_key: The key carried by the attempt, globally unique like
            the Sale's own key.
        sale: The Sale this attempt produced, only while ``confirmed``.
        status: ``pending``, ``confirmed`` or ``failed``.
        failure_code: Optional operational code for a failed attempt.
        created_at / claimed_at / lease_expires_at: The attempt's claim
            window. ``claimed_at`` is fixed at creation and the five-minute
            lease is never renewed.
        resolved_at: When the attempt reached a terminal state.
        presented_at: When the server rendered the confirmed result; it means
            "presented", not "read".
        acknowledged_at: The explicit acknowledgment that unblocks new sales.
    """

    class Status(models.TextChoices):
        """State of a sale-confirmation attempt."""

        PENDING = "pending", "Pendiente"
        CONFIRMED = "confirmed", "Confirmada"
        FAILED = "failed", "Fallida"

    actor = models.ForeignKey(
        "accounts.User",
        on_delete=models.PROTECT,
        related_name="sale_confirmation_attempts",
        verbose_name="actor",
    )
    idempotency_key = models.CharField(
        "clave de idempotencia",
        max_length=64,
        unique=True,
        help_text="Clave del intento; única en la base de datos.",
    )
    sale = models.OneToOneField(
        Sale,
        on_delete=models.PROTECT,
        related_name="confirmation_attempt",
        verbose_name="venta",
        null=True,
        blank=True,
    )
    status = models.CharField(
        "estado",
        max_length=10,
        choices=Status.choices,
        default=Status.PENDING,
    )
    failure_code = models.CharField(
        "código de falla",
        max_length=64,
        blank=True,
        default="",
    )
    # Not auto_now_add: creation and claim are stamped with the same instant
    # so the row-level ``created_at <= claimed_at`` check holds on insert.
    created_at = models.DateTimeField(
        "fecha de creación",
        default=timezone.now,
        editable=False,
    )
    claimed_at = models.DateTimeField(
        "fecha de reclamo",
    )
    lease_expires_at = models.DateTimeField(
        "vencimiento del reclamo",
    )
    resolved_at = models.DateTimeField(
        "fecha de resolución",
        null=True,
        blank=True,
    )
    presented_at = models.DateTimeField(
        "fecha de presentación",
        null=True,
        blank=True,
    )
    acknowledged_at = models.DateTimeField(
        "fecha de reconocimiento",
        null=True,
        blank=True,
    )

    class Meta:
        """Metadata and row-level guarantees for the attempt.

        The database, not only the service, is part of the contract: a
        ``pending`` or ``failed`` attempt has no Sale, a ``confirmed`` one
        must have it, terminal states carry ``resolved_at``, presentation is
        terminal-only and acknowledgment is confirmed-and-presented-only.
        The timestamp order is enforced in one check so a hand-written row
        cannot describe an impossible chronology.
        """

        verbose_name = "intento de confirmación"
        verbose_name_plural = "intentos de confirmación"
        ordering = ["-created_at"]
        indexes = [
            # Recovery after login queries the actor's attempts (ticket 07);
            # the unique key already indexes the confirmation path.
            models.Index(fields=["actor", "created_at"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(status="pending", sale__isnull=True)
                    | models.Q(status="confirmed", sale__isnull=False)
                    | models.Q(status="failed", sale__isnull=True)
                ),
                name="sale_attempt_status_sale_consistent",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(status="pending", resolved_at__isnull=True)
                    | models.Q(
                        status__in=["confirmed", "failed"],
                        resolved_at__isnull=False,
                    )
                ),
                name="sale_attempt_status_resolution_consistent",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(presented_at__isnull=True)
                    | (
                        models.Q(status__in=["confirmed", "failed"])
                        & models.Q(resolved_at__isnull=False)
                        & models.Q(presented_at__gte=models.F("resolved_at"))
                    )
                ),
                name="sale_attempt_presentation_consistent",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(acknowledged_at__isnull=True)
                    | (
                        models.Q(status="confirmed")
                        & models.Q(presented_at__isnull=False)
                        & models.Q(acknowledged_at__gte=models.F("presented_at"))
                    )
                ),
                name="sale_attempt_acknowledgment_consistent",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(claimed_at__gte=models.F("created_at"))
                    & models.Q(lease_expires_at__gt=models.F("claimed_at"))
                    & (
                        models.Q(resolved_at__isnull=True)
                        | models.Q(resolved_at__gte=models.F("created_at"))
                    )
                    & (
                        models.Q(presented_at__isnull=True)
                        | models.Q(presented_at__gte=models.F("resolved_at"))
                    )
                    & (
                        models.Q(acknowledged_at__isnull=True)
                        | models.Q(acknowledged_at__gte=models.F("presented_at"))
                    )
                ),
                name="sale_attempt_timestamp_order",
            ),
        ]

    def __str__(self) -> str:
        """Return a readable representation of the attempt."""
        return f"Intento {self.idempotency_key} ({self.get_status_display()})"


class ReceiptSequence(UUIDModel):
    """Tracks the last issued receipt number per calendar year.

    One row per year; ``last_number`` is the most recently consumed
    sequence value, formatted into the ``YYYY-NNNNN`` receipt number.
    Uses SELECT ... FOR UPDATE to guarantee sequential, gap-free numbering
    when concurrent sales are confirmed (ADR 0003).

    Attributes:
        year: The calendar year.
        last_number: The most recently issued receipt sequence value.
    """

    year = models.PositiveIntegerField(
        "año",
        unique=True,
    )
    last_number = models.PositiveIntegerField(
        "último número",
        default=0,
    )

    class Meta:
        """Metadata for the ReceiptSequence model."""

        verbose_name = "secuencia de recibo"
        verbose_name_plural = "secuencias de recibos"

    def __str__(self) -> str:
        """Return a readable representation of the receipt sequence."""
        return f"Secuencia {self.year}: #{self.last_number}"
