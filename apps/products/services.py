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

import contextlib
from typing import Any

from django.core.exceptions import ValidationError
from django.core.files import File
from django.core.files.storage import default_storage
from django.db import transaction

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.audit.services import log_action
from apps.products.exceptions import (
    CannotReplaceAndClearPhotoError,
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


def _delete_photo_file(name: str) -> None:
    """Physically delete an orphaned Product photo from storage.

    Called from a ``transaction.on_commit`` callback once the row no longer
    references the file. Storage does not participate in the PostgreSQL
    transaction, so removal must wait until the DB write committed - a
    rollback must never leave a committed database row pointing at an
    already-deleted file, and a committed replacement must not leave the old
    file orphaned on disk. A missing file is tolerated: the photo may already
    be gone (manual cleanup, a previously queued callback), and storage
    deletion must never fail the surrounding operation.

    Args:
        name: The storage name of the photo to delete.
    """
    with contextlib.suppress(FileNotFoundError):
        default_storage.delete(name)


def update_product(
    product: Product,
    *,
    name: str,
    code: str,
    description: str,
    photo: File[Any] | None = None,
    clear_photo: bool = False,
    actor: User | None = None,
) -> Product:
    """Update a Product's display fields through the service.

    Editing a Product has no business rules beyond the non-blank name
    invariant shared with creation. This function is the service seam for
    admin writes so audit wiring lives here, not in the admin: each field
    that actually changed (including the photo) is recorded as a separate
    PRODUCT_UPDATED row.

    The photo lifecycle (ADR 0008, ticket 05) is an explicit three-state
    contract:
    - ``photo=None`` + ``clear_photo=False`` keeps the stored photo;
    - ``photo=<file>`` replaces it (the new file is validated against the
      photo contract through ``_validate_product_photo``, exactly as on
      create - the update never introduces its own validation);
    - ``clear_photo=True`` removes it.
    A new file combined with ``clear_photo=True`` is invalid input and raises
    ``CannotReplaceAndClearPhotoError`` before any write.

    The former photo file (if any) is only physically deleted from storage
    after the DB transaction commits (``transaction.on_commit``), so a
    rollback never leaves a live DB reference pointing at an already-deleted
    file; a missing old file is tolerated. The DB column and the storage are
    therefore never in a mutually inconsistent state.

    Args:
        product: The Product instance to update (already persisted).
        name: The new display name.
        code: The new free-form code; pass the current value to keep it
            (these three text fields are explicitly substituted on every
            call - an omitted field is not "unchanged").
        description: The new description; pass the current value to keep it.
        photo: The new photo file, or ``None`` to keep the photo untouched
            unless ``clear_photo`` is set.
        clear_photo: Whether to remove the stored photo (mutually exclusive
            with ``photo``).
        actor: The User performing the update (audit).

    Returns:
        The updated, already-persisted Product.

    Raises:
        ProductNameRequiredError: If ``name`` is blank after stripping
            surrounding whitespace.
        InvalidProductPhotoError: If ``photo`` violates the photo contract
            (ADR 0008): oversize, not a decodable image, or not JPEG/PNG/WebP.
        CannotReplaceAndClearPhotoError: If both ``photo`` and
            ``clear_photo=True`` are provided together.
    """
    stripped_name = name.strip()
    if not stripped_name:
        raise ProductNameRequiredError()
    _validate_product_photo(photo)
    if photo is not None and clear_photo:
        raise CannotReplaceAndClearPhotoError()

    old_photo_name: str | None = product.photo.name if product.photo else None
    replace_photo = photo is not None
    remove_photo = clear_photo and old_photo_name is not None
    photo_changed = replace_photo or remove_photo

    field_updates: dict[str, str] = {}
    if product.name != stripped_name:
        field_updates["name"] = stripped_name
    if product.code != code.strip():
        field_updates["code"] = code.strip()
    if product.description != description.strip():
        field_updates["description"] = description.strip()

    changed_fields = [*field_updates.keys()]
    if photo_changed:
        changed_fields.append("photo")
    if not changed_fields:
        return product

    old_values: dict[str, object] = {
        field: getattr(product, field) for field in field_updates
    }
    if photo_changed:
        old_values["photo"] = old_photo_name or ""

    with transaction.atomic():
        for field, new_value in field_updates.items():
            setattr(product, field, new_value)
        if photo is not None:
            product.photo = photo
        elif remove_photo:
            product.photo = ""

        product.save(update_fields=changed_fields)

        new_values: dict[str, object] = {
            field: getattr(product, field) for field in field_updates
        }
        if photo_changed:
            new_values["photo"] = product.photo.name if product.photo else ""

        for field in changed_fields:
            log_action(
                user=actor,
                action=AuditLog.Action.PRODUCT_UPDATED,
                entity_type=PRODUCT_ENTITY_TYPE,
                entity_id=product.pk,
                field=field,
                old_value=old_values[field],
                new_value=new_values[field],
            )

        if (replace_photo or remove_photo) and old_photo_name:
            # ``old_photo_name`` is a non-empty str here (narrowed by the
            # ``and``), but the lambda captures it by value so the deferred
            # deletion always targets the replaced/removed file.
            photo_to_delete = old_photo_name
            transaction.on_commit(lambda: _delete_photo_file(photo_to_delete))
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
