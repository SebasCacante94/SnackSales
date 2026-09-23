"""Business logic for the products domain.

Services here handle the product lifecycle: creation, editing, and soft
activation/deactivation (BR-009, FR-010). Products are never physically
deleted - deactivation preserves all historical sales that reference
them, and the active/inactive transition is reversible.

Prices are not managed here; they live in ``apps.pricing`` through
``PriceListItem`` entries.

Every sensitive operation emits its audit record (PRODUCT_CREATED,
PRODUCT_UPDATED, PRODUCT_DEACTIVATED, PRODUCT_ACTIVATED) in the same
transaction as the domain write (``docs/spec-mvp.md`` user story 69).
"""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError
from django.core.files import File
from django.db import transaction

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.audit.services import log_action
from apps.products.exceptions import (
    InvalidProductPhotoError,
    ProductNameRequiredError,
)
from apps.products.models import Product
from apps.products.validators import validate_product_photo

PRODUCT_ENTITY_TYPE = "products.product"


def _validate_product_photo(photo: File[Any] | None) -> None:
    """Validate ``photo`` against the photo contract (ADR 0008, ticket 04).

    The create/update forms reuse ``validate_product_photo`` for early
    feedback, but no application write may depend solely on form validation -
    the services are the authority. The validator raises ``ValidationError``
    (shared with the forms); here each failure is translated to the typed
    domain exception so every caller (views, Django Admin) gets the same
    canonical rejection message.

    Args:
        photo: The uploaded photo file, or ``None``.

    Raises:
        InvalidProductPhotoError: If the photo violates the contract.
    """
    if photo is None:
        return
    try:
        validate_product_photo(photo)
    except ValidationError as exc:
        # Django's ValidationError.__str__ renders the message list repr
        # (e.g. "['...']"); the domain error must carry the plain message so
        # views can attach it inline verbatim.
        message = exc.messages[0] if exc.messages else str(exc)
        raise InvalidProductPhotoError(message) from exc


def create_product(
    *,
    name: str,
    code: str = "",
    description: str = "",
    photo: File[Any] | None = None,
    actor: User | None = None,
) -> Product:
    """Create and persist a new active Product.

    Args:
        name: Display name of the product (required).
        code: Optional free-form product code.
        description: Optional product description.
        photo: Optional product photo uploaded through default_storage.
        actor: The User performing the creation (audit).

    Returns:
        The newly created, already-persisted Product.

    Raises:
        ProductNameRequiredError: If ``name`` is blank after stripping
            surrounding whitespace.
        InvalidProductPhotoError: If ``photo`` violates the photo contract
            (ADR 0008): oversize, not a decodable image, or not JPEG/PNG/WebP.
    """
    stripped_name = name.strip()
    if not stripped_name:
        raise ProductNameRequiredError()
    _validate_product_photo(photo)
    product = Product(
        name=stripped_name,
        code=code.strip(),
        description=description.strip(),
        is_active=True,
    )
    if photo is not None:
        product.photo = photo
    with transaction.atomic():
        product.save()
        log_action(
            user=actor,
            action=AuditLog.Action.PRODUCT_CREATED,
            entity_type=PRODUCT_ENTITY_TYPE,
            entity_id=product.pk,
        )
    return product


def update_product(
    product: Product,
    *,
    name: str,
    code: str,
    description: str,
    photo: File[Any] | None = None,
    actor: User | None = None,
) -> Product:
    """Update a Product's display fields through the service.

    Editing a Product has no business rules beyond the non-blank name
    invariant shared with creation. This function is the service seam for
    admin writes so audit wiring lives here, not in the admin: each field
    that actually changed is recorded as a separate PRODUCT_UPDATED row.

    The photo is compared by its storage name (the actual file bytes are
    never part of the audit trail, which only records that the photo
    changed).

    Args:
        product: The Product instance to update (already persisted).
        name: The new display name.
        code: The new free-form code.
        description: The new description.
        photo: The new photo file, or ``None`` to leave the photo
            untouched.
        actor: The User performing the update (audit).

    Returns:
        The updated, already-persisted Product.

    Raises:
        ProductNameRequiredError: If ``name`` is blank after stripping
            surrounding whitespace.
    """
    stripped_name = name.strip()
    if not stripped_name:
        raise ProductNameRequiredError()

    changed: list[tuple[str, object, object]] = []
    if product.name != stripped_name:
        changed.append(("name", product.name, stripped_name))
    if product.code != code.strip():
        changed.append(("code", product.code, code.strip()))
    if product.description != description.strip():
        changed.append(("description", product.description, description.strip()))
    if photo is not None:
        new_photo_name = photo.name if isinstance(photo, File) else None
        old_photo_name = product.photo.name if product.photo else None
        if old_photo_name != new_photo_name:
            changed.append(("photo", old_photo_name or "", new_photo_name or ""))

    with transaction.atomic():
        if changed:
            for field, _, new_value in changed:
                setattr(product, field, new_value)
            update_fields = [field for field, _, _ in changed]
            product.save(update_fields=update_fields)
            for field, old_value, new_value in changed:
                log_action(
                    user=actor,
                    action=AuditLog.Action.PRODUCT_UPDATED,
                    entity_type=PRODUCT_ENTITY_TYPE,
                    entity_id=product.pk,
                    field=field,
                    old_value=old_value,
                    new_value=new_value,
                )
    return product


def deactivate_product(product: Product, *, actor: User | None = None) -> Product:
    """Soft-deactivate a Product so it cannot be added to new sales.

    Deactivation never touches historical Sale data (BR-009). The
    operation is logically idempotent: deactivating an already-inactive
    Product returns immediately without issuing another UPDATE or firing
    post_save signals, so repeated calls are no-ops (and, on the audit
    side, emit no PRODUCT_DEACTIVATED record).

    Args:
        product: The Product instance to deactivate.
        actor: The User performing the deactivation (audit).

    Returns:
        The deactivated Product (persisted as ``is_active=False``).
    """
    if not product.is_active:
        return product
    with transaction.atomic():
        product.is_active = False
        product.save(update_fields=["is_active"])
        log_action(
            user=actor,
            action=AuditLog.Action.PRODUCT_DEACTIVATED,
            entity_type=PRODUCT_ENTITY_TYPE,
            entity_id=product.pk,
            field="is_active",
            old_value=True,
            new_value=False,
        )
    return product


def activate_product(product: Product, *, actor: User | None = None) -> Product:
    """Re-activate a previously deactivated Product.

    Deactivation is reversible (FR-010/resumable lifecycle), so this
    returns a Product to an active state so it can be offered in new
    sales again. The operation is logically idempotent: activating an
    already-active Product returns immediately without issuing another
    UPDATE or firing post_save signals (and, on the audit side, emits no
    PRODUCT_ACTIVATED record).

    Args:
        product: The Product instance to activate.
        actor: The User performing the reactivation (audit).

    Returns:
        The activated Product (persisted as ``is_active=True``).
    """
    if product.is_active:
        return product
    with transaction.atomic():
        product.is_active = True
        product.save(update_fields=["is_active"])
        log_action(
            user=actor,
            action=AuditLog.Action.PRODUCT_ACTIVATED,
            entity_type=PRODUCT_ENTITY_TYPE,
            entity_id=product.pk,
            field="is_active",
            old_value=False,
            new_value=True,
        )
    return product
