"""Business logic for the products domain.

Services here handle the product lifecycle: creation and soft
deactivation (BR-009, FR-010). Products are never physically deleted -
deactivation preserves all historical sales that reference them.

Prices are not managed here; they live in ``apps.pricing`` through
``PriceListItem`` entries.
"""

from __future__ import annotations

from typing import Any, BinaryIO

from django.core.files import File

from apps.products.models import Product


def create_product(
    *,
    name: str,
    code: str = "",
    description: str = "",
    photo: File[Any] | BinaryIO | None = None,
) -> Product:
    """Create and persist a new active Product.

    Args:
        name: Display name of the product (required).
        code: Optional free-form product code.
        description: Optional product description.
        photo: Optional product photo uploaded through default_storage.

    Returns:
        The newly created, already-persisted Product.
    """
    product = Product(
        name=name,
        code=code,
        description=description,
        is_active=True,
    )
    if photo is not None:
        product.photo = photo
    product.save()
    return product


def deactivate_product(product: Product) -> Product:
    """Soft-deactivate a Product so it cannot be added to new sales.

    Deactivation never touches historical Sale data (BR-009). The
    operation is idempotent: deactivating an already-inactive Product is
    a no-op that saves the unchanged state.

    Args:
        product: The Product instance to deactivate.

    Returns:
        The deactivated Product (persisted as ``is_active=False``).
    """
    product.is_active = False
    product.save(update_fields=["is_active"])
    return product
