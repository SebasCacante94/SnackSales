"""Business logic for the products domain.

Services here handle the product lifecycle: creation, and soft
activation/deactivation (BR-009, FR-010). Products are never physically
deleted - deactivation preserves all historical sales that reference
them, and the active/inactive transition is reversible.

Prices are not managed here; they live in ``apps.pricing`` through
``PriceListItem`` entries.

Audit integration (``PRODUCT_CREATED``, ``PRODUCT_UPDATED``,
``PRODUCT_DEACTIVATED``, ``PRODUCT_ACTIVATED``) is a deliberate later
ticket. The event catalog already defines these values on
``AuditLog.Action``, but emitting records from this module is not wired
yet. Once that ticket is in progress, the record call belongs immediately
after ``save()`` in ``create_product``, and after each branch change in
``deactivate_product`` and ``activate_product``; no service should import
``apps.audit`` until then.
"""

from __future__ import annotations

from typing import Any, BinaryIO

from django.core.files import File

from apps.products.exceptions import ProductNameRequiredError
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

    Raises:
        ProductNameRequiredError: If ``name`` is blank after stripping
            surrounding whitespace.
    """
    stripped_name = name.strip()
    if not stripped_name:
        raise ProductNameRequiredError()
    product = Product(
        name=stripped_name,
        code=code.strip(),
        description=description.strip(),
        is_active=True,
    )
    if photo is not None:
        product.photo = photo
    product.save()
    return product


def deactivate_product(product: Product) -> Product:
    """Soft-deactivate a Product so it cannot be added to new sales.

    Deactivation never touches historical Sale data (BR-009). The
    operation is logically idempotent: deactivating an already-inactive
    Product returns immediately without issuing another UPDATE or firing
    post_save signals, so repeated calls are no-ops.

    Args:
        product: The Product instance to deactivate.

    Returns:
        The deactivated Product (persisted as ``is_active=False``).
    """
    if not product.is_active:
        return product
    product.is_active = False
    product.save(update_fields=["is_active"])
    return product


def activate_product(product: Product) -> Product:
    """Re-activate a previously deactivated Product.

    Deactivation is reversible (FR-010/resumable lifecycle), so this
    returns a Product to an active state so it can be offered in new
    sales again. The operation is logically idempotent: activating an
    already-active Product returns immediately without issuing another
    UPDATE or firing post_save signals.

    Args:
        product: The Product instance to activate.

    Returns:
        The activated Product (persisted as ``is_active=True``).
    """
    if product.is_active:
        return product
    product.is_active = True
    product.save(update_fields=["is_active"])
    return product
