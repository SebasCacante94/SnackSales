"""Pricing models for SnackSales.

A PriceList assigns prices to Products for a given Client. Each Client
must always have exactly one PriceList assigned (enforced at the model
and service level). One list is marked as the default (fallback) list.

Default-list rule: exactly one PriceList is the default once the system
is initialized (FR-014 + spec-mvp US 22). The "at most one" half is
guaranteed at the database level by a partial unique index on
``is_default`` where it is true. The "at least one" half is guaranteed by
the bootstrap data migration (``0005_ensure_default_pricelist``), which
creates the initial default list during a fresh deployment. Service
operations may change WHICH list is default (via ``set_default_pricelist``)
but never reduce the count below one.
"""

from __future__ import annotations

from django.db import models

from core.models import UUIDModel

MIN_PRICE = 50

DEFAULT_PRICELIST_NAME = "Lista predeterminada"


class PriceList(UUIDModel):
    """A named list of product prices.

    One PriceList must be marked as the default (fallback) list used when
    a Client's assigned list does not contain a specific Product, and
    assigned by default to Clients when appropriate.

    Attributes:
        code: Optional free-form price list code. Its format is a pending
            business decision (FR-026); no validation in the MVP.
        name: Display name of the price list.
        is_default: Whether this is the fallback list. Exactly one list
            must have this flag set to True once the system is initialized
            (spec-mvp US 22): the bootstrap migration creates the first, a
            partial unique index forbids a second, and promotion via
            ``set_default_pricelist`` is the only way to change it.
        created_at: Timestamp of list creation.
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
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["is_default"],
                condition=models.Q(is_default=True),
                name="unique_default_pricelist",
            )
        ]

    def __str__(self) -> str:
        """Return the list name with default indicator if applicable."""
        suffix = " (predeterminada)" if self.is_default else ""
        return f"{self.name}{suffix}"


class PriceListItem(UUIDModel):
    """A price entry linking a Product to a PriceList.

    Attributes:
        price_list: The price list this entry belongs to.
        product: The product whose price is being set.
        price: The price for this product in this list, a whole number of
            Colombian pesos (COP) at least ``MIN_PRICE`` (a project design
            decision for the Colombian context, not specified in the PRD).
            COP prices are integer pesos; fractional values are not
            supported.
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
    price = models.PositiveIntegerField(
        "precio",
        help_text="Precio en pesos colombianos (COP) enteros.",
    )

    class Meta:
        """Metadata for the PriceListItem model."""

        verbose_name = "ítem de lista de precios"
        verbose_name_plural = "ítems de listas de precios"
        constraints = [
            models.UniqueConstraint(
                fields=["price_list", "product"],
                name="unique_price_list_product",
            ),
            models.CheckConstraint(
                condition=models.Q(price__gte=MIN_PRICE),
                name="price_list_item_price_min",
            ),
        ]

    def __str__(self) -> str:
        """Return a readable representation of the price entry."""
        return f"{self.price_list.name} - {self.product.name}: {self.price}"
