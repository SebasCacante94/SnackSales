"""Sales domain models for SnackSales.

A Sale is the core business object: a Vendor registers a sale to a Client,
resolves prices, and atomically generates a Receipt as proof of the
transaction.
"""

from decimal import Decimal

from django.db import models

from core.models import UUIDModel


class Sale(UUIDModel):
    """A sale transaction between a Vendor and a Client.

    Attributes:
        client: The client receiving the sale.
        vendor: The vendor who registered the sale.
        status: Current lifecycle state (active, modified, cancelled).
        total: Computed total of all sale items.
        created_at: Timestamp when the sale was registered.
        updated_at: Timestamp of the last modification.
    """

    class Status(models.TextChoices):
        """Lifecycle states for a Sale."""

        ACTIVE = "active", "Activa"
        MODIFIED = "modified", "Modificada"
        CANCELLED = "cancelled", "Cancelada"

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
    total = models.DecimalField(
        "total",
        max_digits=12,
        decimal_places=2,
        default=Decimal("0"),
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

    def __str__(self) -> str:
        """Return a human-readable sale identifier."""
        return f"Venta #{self.pk}"


class SaleItem(UUIDModel):
    """A single line item within a Sale.

    Attributes:
        sale: The parent sale.
        product: The product sold.
        quantity: Number of units sold.
        unit_price: Price per unit, frozen at sale creation time (BR-005).
        subtotal: quantity * unit_price.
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
    unit_price = models.DecimalField(
        "precio unitario",
        max_digits=10,
        decimal_places=2,
        help_text="Precio congelado al momento de la venta.",
    )
    subtotal = models.DecimalField(
        "subtotal",
        max_digits=12,
        decimal_places=2,
    )

    class Meta:
        """Metadata for the SaleItem model.

        A Product may appear at most once per Sale (a vendor adds a line per
        product, never two). The unique ``(sale, product)`` constraint is the
        database-level guard for that invariant. The quantity check keeps a
        line item meaningful: a sale line always has at least one unit.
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
    The receipt number carries the ``YYYY-NNNNN`` format (FR-026/US 36):
    the four-digit year followed by a zero-padded, per-year sequential
    number that is never reused, even if the Sale is later cancelled.

    Attributes:
        sale: The sale this receipt documents (one-to-one).
        number: Sequential receipt number in ``YYYY-NNNNN`` format.
        html_content: The rendered HTML snapshot of the receipt. Kept as
            data so the document stays immutable and independent of later
            template or model changes; rendering is a Presentation-layer
            concern (AGENTS.md, services never render templates) and the
            content is supplied to ``register_sale`` by the caller.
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
    html_content = models.TextField(
        "contenido HTML",
        blank=True,
        default="",
        help_text="Instantánea HTML del comprobante.",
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
