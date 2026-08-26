"""Pricing models for SnackSales.

A PriceList assigns prices to Products for a given Client. Each Client
must always have exactly one PriceList assigned (enforced at the model
and service level). One list is marked as the default (fallback) list.
"""

from __future__ import annotations

from typing import ClassVar

from django.core.exceptions import ValidationError
from django.db import models

from core.models import UUIDModel


class PriceList(UUIDModel):
    """A named list of product prices.

    One PriceList must be marked as the default (fallback) list used when
    a Client's assigned list does not contain a specific Product.

    Attributes:
        name: Display name of the price list.
        is_default: Whether this is the fallback list. Only one list may
            have this flag set to True at any time.
        created_at: Timestamp of list creation.
    """

    name = models.CharField(
        "nombre",
        max_length=200,
    )
    is_default = models.BooleanField(
        "es predeterminada",
        default=False,
    )
    created_at = models.DateTimeField(
        "fecha de creación",
        auto_now_add=True,
    )

    class Meta:
        """Metadata for the PriceList model."""

        verbose_name = "lista de precios"
        verbose_name_plural = "listas de precios"
        ordering: ClassVar[list[str]] = ["name"]

    def __str__(self) -> str:
        """Return the list name with default indicator if applicable."""
        suffix = " (predeterminada)" if self.is_default else ""
        return f"{self.name}{suffix}"

    def clean(self) -> None:
        """Validate that at most one list is marked as default.

        Raises:
            ValidationError: If another PriceList is already the default.
        """
        super().clean()
        if self.is_default:
            existing = PriceList.objects.filter(is_default=True)
            if self.pk:
                existing = existing.exclude(pk=self.pk)
            if existing.exists():
                raise ValidationError(
                    {
                        "is_default": (
                            "Ya existe una lista de precios predeterminada. "
                            "Solo puede haber una."
                        )
                    }
                )


class PriceListItem(UUIDModel):
    """A price entry linking a Product to a PriceList.

    Attributes:
        price_list: The price list this entry belongs to.
        product: The product whose price is being set.
        price: The price for this product in this list.
    """

    price_list = models.ForeignKey(
        PriceList,
        on_delete=models.CASCADE,
        related_name="items",
        verbose_name="lista de precios",
    )
    product = models.ForeignKey(
        "products.Product",
        on_delete=models.CASCADE,
        related_name="price_list_items",
        verbose_name="producto",
    )
    price = models.DecimalField(
        "precio",
        max_digits=10,
        decimal_places=2,
    )

    class Meta:
        """Metadata for the PriceListItem model."""

        verbose_name = "ítem de lista de precios"
        verbose_name_plural = "ítems de listas de precios"
        constraints: ClassVar[list[models.UniqueConstraint]] = [
            models.UniqueConstraint(
                fields=["price_list", "product"],
                name="unique_price_list_product",
            )
        ]

    def __str__(self) -> str:
        """Return a readable representation of the price entry."""
        return f"{self.price_list.name} - {self.product.name}: {self.price}"
