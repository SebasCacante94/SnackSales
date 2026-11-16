"""Write path for the global company logo (ADR 0019).

There is exactly one way to store the logo: :func:`set_company_logo`. The
service validates and re-encodes the already-cropped raster in memory, locks
the singleton row, writes the three variants under a fresh storage token,
captures the real names the backend returns, creates the version row, updates
the singleton and writes the audit rows - the last four inside one database
transaction.

The PostgreSQL transaction is deliberately not presented as atomic with
storage. Two failure paths are explicit:

- a failure while writing any of the three variants deletes the names already
  written and raises :class:`CompanyLogoStorageError`; the existing singleton,
  its version and its audit history remain untouched;
- a database failure after the three files were written rolls the transaction
  back and leaves the files as unreferenced orphans under a token no version
  row points at. A retry uses a fresh token, so it can never collide with the
  orphan, and the manual cleanup command (a later ticket) can remove it.

The service never deletes or recreates the singleton: the row exists from its
data migration and every write path locks and updates it.
"""

from __future__ import annotations

import contextlib
from typing import Any, cast
from uuid import UUID

from django.core.files import File
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.permissions import has_permission
from apps.audit.models import AuditLog
from apps.audit.services import log_action
from apps.company.exceptions import (
    CompanyLogoPermissionDeniedError,
    CompanyLogoStorageError,
    InvalidCompanyLogoShapeError,
)
from apps.company.images import ProcessedLogo, process_logo_image
from apps.company.models import (
    COMPANY_LOGO_ID,
    CompanyLogo,
    CompanyLogoVersion,
)
from apps.company.shapes import (
    COMPANY_LOGO_SHAPE_LABELS,
    DEFAULT_LOGO_SHAPE,
    LogoShape,
    is_logo_shape,
)
from core.models import generate_uuid7

#: Stable audit identifier of the global identity, not a business entity.
COMPANY_LOGO_ENTITY_TYPE = "company.companylogo"

#: The codename that gates every logo write (ADR 0019).
COMPANY_LOGO_PERMISSION = "company.manage_logo"

#: The real storage name keys, in the order the three variants are written.
_VARIANT_KEYS: tuple[str, ...] = ("master", "display", "small")


def set_company_logo(
    *,
    actor: User | None = None,
    image: File[Any],
    shape: LogoShape = DEFAULT_LOGO_SHAPE,
) -> CompanyLogo:
    """Store a new version of the global logo.

    Args:
        actor: The Administrator performing the change. ``None`` is never
            authorized.
        image: The square, already-cropped PNG/JPEG/WebP upload.
        shape: The shape to apply to the display and small variants.

    Returns:
        The updated singleton with its new version and real storage names.

    Raises:
        CompanyLogoPermissionDeniedError: If ``actor`` does not effectively
            hold ``company.manage_logo``.
        InvalidCompanyLogoShapeError: If ``shape`` is outside the closed
            vocabulary.
        InvalidCompanyLogoError: If the image violates the logo contract.
        CompanyLogoStorageError: If writing any variant fails. The variants
            already written are deleted before raising.
    """
    if actor is None or not has_permission(actor, COMPANY_LOGO_PERMISSION):
        raise CompanyLogoPermissionDeniedError()
    if not is_logo_shape(shape):
        raise InvalidCompanyLogoShapeError()

    processed = process_logo_image(image, shape=shape)

    with transaction.atomic():
        logo = CompanyLogo.objects.select_for_update().get(pk=COMPANY_LOGO_ID)
        previous_version = logo.version
        previous_shape = cast(LogoShape, logo.shape)
        previous_logo_label = f"v{previous_version}" if logo.has_logo else ""
        new_version = previous_version + 1
        token = generate_uuid7()
        names = _write_variants(processed, token)
        now = timezone.now()

        CompanyLogoVersion.objects.create(
            version=new_version,
            token=token,
            master_name=names["master"],
            display_name=names["display"],
            small_name=names["small"],
            created_at=now,
        )

        logo.version = new_version
        logo.shape = shape
        logo.master = names["master"]
        logo.display = names["display"]
        logo.small = names["small"]
        logo.updated_at = now
        logo.save(
            update_fields=[
                "version",
                "shape",
                "master",
                "display",
                "small",
                "updated_at",
            ]
        )

        log_action(
            user=actor,
            action=AuditLog.Action.COMPANY_LOGO_UPDATED,
            entity_type=COMPANY_LOGO_ENTITY_TYPE,
            entity_id=COMPANY_LOGO_ID,
            field="logo",
            old_value=previous_logo_label,
            new_value=f"v{new_version}",
        )
        if previous_shape != shape:
            log_action(
                user=actor,
                action=AuditLog.Action.COMPANY_LOGO_UPDATED,
                entity_type=COMPANY_LOGO_ENTITY_TYPE,
                entity_id=COMPANY_LOGO_ID,
                field="shape",
                old_value=COMPANY_LOGO_SHAPE_LABELS[previous_shape],
                new_value=COMPANY_LOGO_SHAPE_LABELS[shape],
            )

    return logo


def _write_variants(
    processed: ProcessedLogo,
    token: UUID,
) -> dict[str, str]:
    """Write the three variants under ``token`` and return their real names.

    The names are exactly what ``storage.save()`` returns, which may differ
    from the requested ``master.png``/``display.png``/``small.png`` if the
    backend resolves a collision. No caller may reconstruct a path from the
    requested name.

    On any write failure the variants already written are deleted before the
    error is translated, so a storage failure never leaves the live identity
    pointing at a half-written attempt.

    Args:
        processed: The three encoded PNG payloads.
        token: The UUID directory of this attempt.

    Returns:
        A mapping from ``master``/``display``/``small`` to the real names.

    Raises:
        CompanyLogoStorageError: If any variant cannot be written.
    """
    payloads = {
        "master": processed.master,
        "display": processed.display,
        "small": processed.small,
    }
    names: dict[str, str] = {}
    try:
        for key in _VARIANT_KEYS:
            requested = f"company/logo/{token}/{key}.png"
            names[key] = default_storage.save(requested, ContentFile(payloads[key]))
    except Exception as exc:
        # Storage backends signal failures with their own exception types
        # (OSError locally, provider exceptions elsewhere). Every one of them
        # must trigger the cleanup of this attempt - the previous logo is the
        # one that stays live - so the broad catch is deliberate here.
        for written_name in names.values():
            with contextlib.suppress(OSError):
                default_storage.delete(written_name)
        raise CompanyLogoStorageError() from exc
    return names
