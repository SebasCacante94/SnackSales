"""Client model for SnackSales.

A Client represents a small store or food stall that a Vendor visits on their
route. Each Client is assigned exactly one PriceList, which determines the
prices offered to them during a sale.
"""

from django.db import models

from core.models import UUIDModel


class Client(UUIDModel):
    """A small store or food stall that receives sales from a Vendor.

    Attributes:
        code: Optional free-form client code. Its format is a pending
            business decision (FR-026); no validation in the MVP.
        name: Display name of the client (e.g. store name).
        phone: Optional contact phone number.
        address: Optional physical address or route description.
        municipality: Optional municipality where the client is located.
        department: Optional department (state) where the client is located.
        contact_info: Optional additional contact information (e.g. owner name,
            email, WhatsApp).
        nit: Optional tax identification number (NIT) for Colombian clients.
        is_active: Soft deactivation flag - inactive clients cannot have new
            sales registered against them, but historical data is preserved.
        created_at: Timestamp of client creation.
        price_list: The price list assigned to this client for price resolution.
    """

    code = models.CharField(
        "código",
        max_length=50,
        blank=True,
        default="",
    )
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
    municipality = models.CharField(
        "municipio",
        max_length=100,
        blank=True,
        default="",
    )
    department = models.CharField(
        "departamento",
        max_length=100,
        blank=True,
        default="",
    )
    contact_info = models.TextField(
        "info de contacto",
        blank=True,
        default="",
    )
    nit = models.CharField(
        "NIT",
        max_length=30,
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
        ordering = ["name"]

    def __str__(self) -> str:
        """Return the client's display name."""
        return self.name
