"""Sales domain models for SnackSales.

A Sale is the core business object: a Vendor registers a sale to a Client,
resolves prices, and atomically generates a Receipt as proof of the
transaction.
"""

from typing import ClassVar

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
        default=0,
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
        ordering: ClassVar[list[str]] = ["-created_at"]
        indexes: ClassVar[list[models.Index]] = [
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
        """Metadata for the SaleItem model."""

        verbose_name = "ítem de venta"
        verbose_name_plural = "ítems de venta"

    def __str__(self) -> str:
        """Return a readable representation of the sale item."""
        return f"{self.product} x{self.quantity}"


class Receipt(UUIDModel):
    """An internally-generated receipt for a completed Sale.

    Generated atomically in the same transaction that confirms the Sale.
    The receipt number is sequential per calendar year (FR-026).

    Attributes:
        sale: The sale this receipt documents (one-to-one).
        number: Sequential receipt number within the year.
        issued_at: Timestamp of receipt generation.
    """

    sale = models.OneToOneField(
        Sale,
        on_delete=models.CASCADE,
        related_name="receipt",
        verbose_name="venta",
    )
    number = models.PositiveIntegerField(
        "número",
    )
    issued_at = models.DateTimeField(
        "fecha de emisión",
        auto_now_add=True,
    )

    class Meta:
        """Metadata for the Receipt model."""

        verbose_name = "recibo"
        verbose_name_plural = "recibos"
        ordering: ClassVar[list[str]] = ["-issued_at"]

    def __str__(self) -> str:
        """Return a human-readable receipt identifier."""
        return f"Recibo #{self.number}"


class ReceiptSequence(UUIDModel):
    """Tracks the last issued receipt number per calendar year.

    Uses SELECT ... FOR UPDATE to guarantee sequential, gap-free numbering
    when concurrent sales are confirmed (ADR 0003).

    Attributes:
        year: The calendar year.
        last_number: The most recently issued receipt number.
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
