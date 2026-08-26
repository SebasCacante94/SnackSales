"""Product model for SnackSales.

A Product represents a snack item (e.g. a bag of chips) that can be sold
to Clients through the Vendor sales flow.
"""

from typing import ClassVar

from django.db import models

from core.models import UUIDModel


class Product(UUIDModel):
    """A snack product available for sale.

    Attributes:
        name: Display name of the product.
        description: Optional longer description of the product.
        price: Base retail price. This is used as a reference; actual sale
            prices are resolved through PriceList assignments.
        is_active: Soft deactivation flag - inactive products cannot be
            added to new sales, but remain visible in historical data.
        photo: Optional product photo.
        created_at: Timestamp of product creation.
    """

    name = models.CharField(
        "nombre",
        max_length=200,
    )
    description = models.TextField(
        "descripción",
        blank=True,
        default="",
    )
    price = models.DecimalField(
        "precio base",
        max_digits=10,
        decimal_places=2,
    )
    is_active = models.BooleanField(
        "activo",
        default=True,
    )
    photo = models.ImageField(
        "foto",
        upload_to="products/",
        blank=True,
        default="",
    )
    created_at = models.DateTimeField(
        "fecha de creación",
        auto_now_add=True,
    )

    class Meta:
        """Metadata for the Product model."""

        verbose_name = "producto"
        verbose_name_plural = "productos"
        ordering: ClassVar[list[str]] = ["name"]

    def __str__(self) -> str:
        """Return the product's display name."""
        return self.name
