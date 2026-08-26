"""Client model for SnackSales.

A Client represents a small store or food stall that a Vendor visits on their
route. Each Client is assigned exactly one PriceList, which determines the
prices offered to them during a sale.
"""

from typing import ClassVar

from django.db import models

from core.models import UUIDModel


class Client(UUIDModel):
    """A small store or food stall that receives sales from a Vendor.

    Attributes:
        name: Display name of the client (e.g. store name).
        phone: Optional contact phone number.
        address: Optional physical address or route description.
        is_active: Soft deactivation flag - inactive clients cannot have new
            sales registered against them, but historical data is preserved.
        created_at: Timestamp of client creation.
        price_list: The price list assigned to this client for price resolution.
    """

    name = models.CharField(
        "nombre",
        max_length=200,
    )
    phone = models.CharField(
        "teléfono",
        max_length=30,
        blank=True,
        default="",
    )
    address = models.TextField(
        "dirección",
        blank=True,
        default="",
    )
    is_active = models.BooleanField(
        "activo",
        default=True,
    )
    created_at = models.DateTimeField(
        "fecha de creación",
        auto_now_add=True,
    )
    price_list = models.ForeignKey(
        "pricing.PriceList",
        on_delete=models.PROTECT,
        related_name="clients",
        verbose_name="lista de precios",
    )

    class Meta:
        """Metadata for the Client model."""

        verbose_name = "cliente"
        verbose_name_plural = "clientes"
        ordering: ClassVar[list[str]] = ["name"]

    def __str__(self) -> str:
        """Return the client's display name."""
        return self.name
