"""Product model for SnackSales.

A Product represents a snack item (e.g. a bag of chips) that can be sold
to Clients through the Vendor sales flow.
"""

from django.db import models

from core.models import UUIDModel


class Product(UUIDModel):
    """A snack product available for sale.

    Attributes:
        code: Optional free-form product code. Its format is a pending
            business decision (FR-026); no validation in the MVP.
        name: Display name of the product.
        description: Optional longer description of the product.
        is_active: Soft deactivation flag - inactive products cannot be
            added to new sales, but remain visible in historical data.
        photo: Optional product photo.
        created_at: Timestamp of product creation.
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
    description = models.TextField(
        "descripción",
        blank=True,
        default="",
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
        ordering = ["name"]

    def __str__(self) -> str:
        """Return the product's display name."""
        return self.name
