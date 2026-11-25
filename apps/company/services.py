"""Write paths for the global company logo (ADR 0019).

There are three use cases, all in this module so the singleton has one write
authority:

- :func:`set_company_logo` stores a new uploaded image;
- :func:`change_company_logo_shape` regenerates the shaped variants from the
  already stored master, without a new upload;
- :func:`remove_company_logo` clears the current identity back to the initial
  fallback without deleting the retained versions.

The two save paths validate and process in memory first, lock the singleton
row, write every variant under a fresh storage token, capture the real names
the backend returns, create the version row, update the singleton and write
the audit rows - the last four inside one database transaction. Removal writes
no files and no version row: it increments the version, clears the current
fields and audits the real change under the same lock. Both the shape-only
path and removal report whether they actually changed anything, so no view has
to re-derive that decision from a version comparison or a second read.

The PostgreSQL transaction is deliberately not presented as atomic with
storage. Two failure paths are explicit:

- a failure while writing any of the six files (the three logo variants and the
  three derived Site icons) deletes the names already written and raises
  :class:`CompanyLogoStorageError`; the existing singleton, its version and its
  audit history remain untouched;
- a database failure after the six files were written rolls the transaction
  back and leaves the files as unreferenced orphans under a token no version
  row points at. A retry uses a fresh token, so it can never collide with the
  orphan, and the manual orphan-cleanup command can remove it.

The service never deletes or recreates the singleton: the row exists from its
data migration and every write path locks and updates it.
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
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
    CompanyLogoMasterUnavailableError,
    CompanyLogoNotSetError,
    CompanyLogoPermissionDeniedError,
    CompanyLogoStorageError,
    CompanyLogoVersionConflictError,
    InvalidCompanyLogoError,
    InvalidCompanyLogoShapeError,
)
from apps.company.images import (
    ProcessedLogo,
    process_logo_image,
    process_master_image,
)
from apps.company.models import (
    COMPANY_LOGO_ID,
    CompanyLogo,
    CompanyLogoVersion,
)
from apps.company.pruning import (
    LOGO_STORAGE_ROOT,
    prune_company_logo_versions,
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

#: The requested file name of each payload, in write order. The first three
#: are the logo variants; the last three are the Site icons derived from the
#: same master (ADR 0022) and are committed as one version. The service still
#: stores whatever real name the backend returns, never these names.
_VARIANT_FILENAMES: dict[str, str] = {
    "master": "master.png",
    "display": "display.png",
    "small": "small.png",
    "site_icon_32": "site_icon_32.png",
    "site_icon_ico": "site_icon.ico",
    "apple_touch_icon": "apple_touch_icon.png",
}


@dataclass(frozen=True, slots=True)
class LogoChange:
    """The resulting singleton and whether the call actually wrote a change.

    A shape-only save and a removal are both idempotent: the page must tell a
    real change from a no-op for its flash message. The service is the
    authority for that decision, so it reports it here instead of making the
    view compare versions or re-read the row (AGENTS section 3).

    Attributes:
        logo: The singleton after the call.
        changed: Whether this call created a version or wrote an audit row, or
            only confirmed the requested state was already current.
    """

    logo: CompanyLogo
    changed: bool


def set_company_logo(
    *,
    actor: User | None = None,
    image: File[Any],
    shape: LogoShape | None = None,
) -> CompanyLogo:
    """Store a new version of the global logo.

    Args:
        actor: The Administrator performing the change. ``None`` is never
            authorized.
        image: The square, already-cropped PNG/JPEG/WebP upload.
        shape: The shape to apply to the display and small variants. ``None``
            means the caller did not send one; the stored shape is preserved
            (circular while no logo exists), so a direct or legacy image post
            never silently re-masks a rounded or square logo.

    Returns:
        The updated singleton with its new version and real storage names.

    Raises:
        CompanyLogoPermissionDeniedError: If ``actor`` does not effectively
            hold ``company.manage_logo``.
        InvalidCompanyLogoShapeError: If a submitted ``shape`` is outside the
            closed vocabulary.
        InvalidCompanyLogoError: If the image violates the logo contract.
        CompanyLogoStorageError: If writing any variant fails. The variants
            already written are deleted before raising.
    """
    if actor is None or not has_permission(actor, COMPANY_LOGO_PERMISSION):
        raise CompanyLogoPermissionDeniedError()
    if shape is not None and not is_logo_shape(shape):
        raise InvalidCompanyLogoShapeError()

    effective_shape = shape if shape is not None else _stored_shape()
    processed = process_logo_image(image, shape=effective_shape)

    with transaction.atomic():
        logo = CompanyLogo.objects.select_for_update().get(pk=COMPANY_LOGO_ID)
        return _store_processed_version(
            logo,
            processed,
            actor=actor,
            shape=effective_shape,
        )


def change_company_logo_shape(
    *,
    actor: User | None = None,
    shape: LogoShape,
    expected_version: int,
) -> LogoChange:
    """Regenerate display and small variants with a new shape only.

    The current master is read from storage, re-encoded and written back under
    a fresh version token together with the two new shaped variants. No image
    is uploaded, so the Administrator does not repeat the crop. The singleton
    is locked before ``expected_version`` is compared: a page opened before
    another Administrator's change is rejected instead of re-applying the old
    shape or resurrecting its files.

    Args:
        actor: The Administrator performing the change. ``None`` is never
            authorized.
        shape: The new shape from the closed vocabulary.
        expected_version: The version the caller's page rendered.

    Returns:
        The updated singleton and ``changed=False`` when the requested shape
        already matches the stored one (no version bump, no audit row).

    Raises:
        CompanyLogoPermissionDeniedError: If ``actor`` does not effectively
            hold ``company.manage_logo``.
        InvalidCompanyLogoShapeError: If ``shape`` is outside the closed
            vocabulary.
        CompanyLogoVersionConflictError: If the locked row's version differs
            from ``expected_version``. Nothing is written.
        CompanyLogoNotSetError: If the identity has no logo to regenerate.
        CompanyLogoMasterUnavailableError: If the stored master cannot be
            read or decoded. Nothing is written.
        CompanyLogoStorageError: If writing any variant fails, after the
            variants already written by this attempt are deleted.
    """
    if actor is None or not has_permission(actor, COMPANY_LOGO_PERMISSION):
        raise CompanyLogoPermissionDeniedError()
    if not is_logo_shape(shape):
        raise InvalidCompanyLogoShapeError()

    with transaction.atomic():
        logo = CompanyLogo.objects.select_for_update().get(pk=COMPANY_LOGO_ID)
        # The version is compared after the row lock, so a concurrent change
        # committed before this transaction acquired the lock is visible here.
        if logo.version != expected_version:
            raise CompanyLogoVersionConflictError()
        if not logo.has_logo:
            raise CompanyLogoNotSetError()
        if cast(LogoShape, logo.shape) == shape:
            return LogoChange(logo=logo, changed=False)

        master = read_company_logo_master(logo)
        try:
            processed = process_master_image(master, shape=shape)
        except InvalidCompanyLogoError as exc:
            raise CompanyLogoMasterUnavailableError() from exc
        changed_logo = _store_processed_version(
            logo,
            processed,
            actor=actor,
            shape=shape,
            audit_logo=False,
        )
        return LogoChange(logo=changed_logo, changed=True)


def remove_company_logo(*, actor: User | None = None) -> LogoChange:
    """Clear the current logo and return the identity to its initial fallback.

    The version increments and the current fields are emptied, but no version
    row and no file is deleted: earlier versions stay served by their
    versioned URLs until their retention expires. The same post-commit prune as
    a normal save then removes only the versions already past that window. The
    shape returns to the documented circular default.

    Args:
        actor: The Administrator performing the removal. ``None`` is never
            authorized.

    Returns:
        The updated singleton and ``changed=False`` when there is no logo and
        the shape is already circular (no version bump, no audit row).

    Raises:
        CompanyLogoPermissionDeniedError: If ``actor`` does not effectively
            hold ``company.manage_logo``.
    """
    if actor is None or not has_permission(actor, COMPANY_LOGO_PERMISSION):
        raise CompanyLogoPermissionDeniedError()

    with transaction.atomic():
        logo = CompanyLogo.objects.select_for_update().get(pk=COMPANY_LOGO_ID)
        previous_version = logo.version
        previous_shape = cast(LogoShape, logo.shape)
        had_logo = logo.has_logo
        if not had_logo and previous_shape == DEFAULT_LOGO_SHAPE:
            return LogoChange(logo=logo, changed=False)

        new_version = previous_version + 1
        logo.version = new_version
        logo.shape = DEFAULT_LOGO_SHAPE
        logo.master = ""
        logo.display = ""
        logo.small = ""
        logo.site_icon_32 = ""
        logo.site_icon_ico = ""
        logo.apple_touch_icon = ""
        logo.updated_at = None
        logo.save(
            update_fields=[
                "version",
                "shape",
                "master",
                "display",
                "small",
                "site_icon_32",
                "site_icon_ico",
                "apple_touch_icon",
                "updated_at",
            ]
        )

        if had_logo:
            log_action(
                user=actor,
                action=AuditLog.Action.COMPANY_LOGO_UPDATED,
                entity_type=COMPANY_LOGO_ENTITY_TYPE,
                entity_id=COMPANY_LOGO_ID,
                field="logo",
                old_value=f"v{previous_version}",
                new_value="",
            )
        if previous_shape != DEFAULT_LOGO_SHAPE:
            log_action(
                user=actor,
                action=AuditLog.Action.COMPANY_LOGO_UPDATED,
                entity_type=COMPANY_LOGO_ENTITY_TYPE,
                entity_id=COMPANY_LOGO_ID,
                field="shape",
                old_value=COMPANY_LOGO_SHAPE_LABELS[previous_shape],
                new_value=COMPANY_LOGO_SHAPE_LABELS[DEFAULT_LOGO_SHAPE],
            )

        _schedule_logo_prune()

    return LogoChange(logo=logo, changed=True)


def _schedule_logo_prune() -> None:
    """Queue the retention prune for after this write transaction commits.

    A save must never advertise a retained version it already deleted (or keep
    a file whose row no longer exists), so pruning waits for the commit.
    Retention is best effort: a prune that fails must not turn a committed save
    into an error for the Administrator, and the next successful save retries.
    """
    transaction.on_commit(_run_logo_prune)


def _run_logo_prune() -> None:
    """Run the prune without letting a maintenance failure escape the request."""
    # The save and its audit rows already committed. Version rows survive a
    # failed filesystem deletion, so leftovers are retried by the next
    # successful save; surfacing this would only confuse the Administrator.
    with contextlib.suppress(Exception):
        prune_company_logo_versions()


def _stored_shape() -> LogoShape:
    """Return the stored shape an image upload without one must preserve.

    The Empresa form always submits the selected shape, so this is the
    service's defensive rule for a direct or legacy post: a new image must not
    silently re-mask a rounded or square logo. The read happens before
    processing; a concurrent shape change between this read and the lock is
    outside the UI's path (the UI sends the shape), and the stored value is
    always from the closed vocabulary.
    """
    stored = (
        CompanyLogo.objects.filter(pk=COMPANY_LOGO_ID)
        .only("shape")
        .values_list("shape", flat=True)
        .first()
    )
    return cast(LogoShape, stored) if stored is not None else DEFAULT_LOGO_SHAPE


def _store_processed_version(
    logo: CompanyLogo,
    processed: ProcessedLogo,
    *,
    actor: User,
    shape: LogoShape,
    audit_logo: bool = True,
) -> CompanyLogo:
    """Write one processed version of the (already locked) singleton.

    Shared by the upload path and the shape-only path: both create a version
    row, move the singleton to the new real names and audit the shape when it
    changed. Only the upload path audits ``logo``; a shape-only regeneration
    keeps the same image and is audited as a shape change alone.

    Args:
        logo: The locked singleton row.
        processed: The six encoded payloads to store.
        actor: The authorized Administrator.
        shape: The shape the variants carry.
        audit_logo: Whether the image itself changed (a new upload).

    Returns:
        The updated singleton.
    """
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
        site_icon_32_name=names["site_icon_32"],
        site_icon_ico_name=names["site_icon_ico"],
        apple_touch_icon_name=names["apple_touch_icon"],
        created_at=now,
    )

    logo.version = new_version
    logo.shape = shape
    logo.master = names["master"]
    logo.display = names["display"]
    logo.small = names["small"]
    logo.site_icon_32 = names["site_icon_32"]
    logo.site_icon_ico = names["site_icon_ico"]
    logo.apple_touch_icon = names["apple_touch_icon"]
    logo.updated_at = now
    logo.save(
        update_fields=[
            "version",
            "shape",
            "master",
            "display",
            "small",
            "site_icon_32",
            "site_icon_ico",
            "apple_touch_icon",
            "updated_at",
        ]
    )

    if audit_logo:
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

    _schedule_logo_prune()

    return logo


def read_company_logo_master(logo: CompanyLogo) -> bytes:
    """Read the stored master bytes, translating a storage failure.

    Shared by the shape-only path and the Site icon backfill: both regenerate
    derived files from the current master and neither may treat a missing or
    unreadable master as a new upload.

    Raises:
        CompanyLogoMasterUnavailableError: If the master has no name or the
            storage backend cannot open it.
    """
    master_name = logo.master.name
    if not master_name:
        raise CompanyLogoMasterUnavailableError()
    try:
        with default_storage.open(master_name, "rb") as stored:
            return cast(bytes, stored.read())
    except OSError as exc:
        raise CompanyLogoMasterUnavailableError() from exc


def _write_variants(
    processed: ProcessedLogo,
    token: UUID,
) -> dict[str, str]:
    """Write the six files under ``token`` and return their real names.

    The names are exactly what ``storage.save()`` returns, which may differ
    from the requested names (``master.png``, ``site_icon.ico``, ...) if the
    backend resolves a collision. No caller may reconstruct a path from the
    requested name.

    On any write failure every file already written by this attempt is deleted
    before the error is translated, so a storage failure never leaves the live
    identity pointing at a half-written attempt.

    Args:
        processed: The six encoded payloads.
        token: The UUID directory of this attempt.

    Returns:
        A mapping from each variant key to its real storage name.

    Raises:
        CompanyLogoStorageError: If any file cannot be written.
    """
    payloads = {
        "master": processed.master,
        "display": processed.display,
        "small": processed.small,
        "site_icon_32": processed.site_icon_32,
        "site_icon_ico": processed.site_icon_ico,
        "apple_touch_icon": processed.apple_touch_icon,
    }
    names: dict[str, str] = {}
    try:
        for key, filename in _VARIANT_FILENAMES.items():
            requested = f"{LOGO_STORAGE_ROOT}/{token}/{filename}"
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
