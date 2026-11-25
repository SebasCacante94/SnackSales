"""Backfill the derived Site icons of an existing Company logo (ADR 0022).

A logo stored before ADR 0022 has its three core files but no derived Site icon
names. Re-uploading the image would create a new version and change the visible
identity, so the repair is a maintenance operation instead: read the current
master and shape, regenerate the three variants exactly as the normal write
path would, and add their names to the current version.

The files are content-addressed with the full SHA-256, which is what makes the
operation idempotent. A repeated run reuses matching files, a failed run can be
retried without accumulating alternatives, and a different file at the same
deterministic path is an integrity error rather than something to overwrite. A
complete identity is left untouched: re-pointing a logo written by the normal
save path would orphan its existing Site icon files.

The backfill preserves ``version``, ``created_at`` and ``updated_at`` and
writes no audit row: it repairs a derived asset, it does not change the logo.
The singleton row is locked for the whole run, so it never competes with a
normal save or shape change.
"""

from __future__ import annotations

import contextlib
import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import cast
from uuid import UUID

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import DatabaseError, transaction

from apps.company.exceptions import (
    SITE_ICON_BACKFILL_ALTERNATIVE_NAME_MESSAGE,
    SITE_ICON_BACKFILL_COLLISION_MESSAGE,
    SITE_ICON_BACKFILL_IDENTITY_MISSING_MESSAGE,
    SITE_ICON_BACKFILL_MASTER_UNAVAILABLE_MESSAGE,
    SITE_ICON_BACKFILL_STORAGE_MESSAGE,
    SITE_ICON_BACKFILL_UNREADABLE_MESSAGE,
    SITE_ICON_BACKFILL_VERSION_MISSING_MESSAGE,
    CompanyLogoMasterUnavailableError,
    CompanyLogoSiteIconBackfillError,
    InvalidCompanyLogoError,
)
from apps.company.images import process_site_icons
from apps.company.models import (
    COMPANY_LOGO_ID,
    CompanyLogo,
    CompanyLogoVersion,
)
from apps.company.pruning import LOGO_STORAGE_ROOT
from apps.company.services import read_company_logo_master
from apps.company.shapes import LogoShape
from apps.company.site_icons import SITE_ICON_VARIANTS, SiteIconVariant

#: The deterministic file name of each variant. The digest is the full SHA-256
#: of the exact bytes, so equal content always resolves to the same path.
_BACKFILL_FILENAMES: dict[SiteIconVariant, str] = {
    "32": "site_icon_32-{digest}.png",
    "ico": "site_icon-{digest}.ico",
    "apple": "apple_touch_icon-{digest}.png",
}


@dataclass(frozen=True, slots=True)
class SiteIconBackfill:
    """What one backfill run found, wrote and kept.

    Attributes:
        version: The current logo version the run addressed, or ``None`` when
            the identity has no logo and there was nothing to backfill.
        dry_run: Whether the run only verified and reported.
        changed: Whether the run wrote files or names, or (on a dry run)
            whether it would. ``False`` means the identity is already complete
            and a repeated run is a no-op.
        written: The storage names actually written by this run. Empty on a
            dry run and on a no-op.
        would_write: The deterministic names a dry run would write. Empty on a
            real run.
        reused: The storage names kept as they were. On a legacy repair these
            are deterministic names that already carried the expected bytes; on
            a complete identity they are the existing names, which the backfill
            deliberately does not touch.
    """

    version: int | None
    dry_run: bool
    changed: bool
    written: tuple[str, ...]
    would_write: tuple[str, ...]
    reused: tuple[str, ...]


def site_icon_backfill_name(
    *,
    token: UUID,
    variant: SiteIconVariant,
    content: bytes,
) -> str:
    """Return the deterministic storage name of one backfilled Site icon.

    The name lives under the current version token and carries the full
    SHA-256 of the exact bytes. It is a pure function, so the command, the
    service and the tests share one definition of "the same file".
    """
    digest = hashlib.sha256(content).hexdigest()
    filename = _BACKFILL_FILENAMES[variant].format(digest=digest)
    return f"{LOGO_STORAGE_ROOT}/{token}/{filename}"


def backfill_company_logo_site_icons(*, dry_run: bool = False) -> SiteIconBackfill:
    """Complete the Site icons of the current logo without bumping its version.

    Args:
        dry_run: When true, verify the deterministic names and report what the
            run would do without writing files or names.

    Returns:
        The addressed version, whether anything was (or would be) changed, the
        files written by this run and the matching files reused.

    Raises:
        CompanyLogoSiteIconBackfillError: If the singleton or the current
            version row is missing, the master cannot be read or decoded, the
            storage fails, a deterministic name holds different bytes, or the
            storage returns an alternative name.
    """
    written: list[str] = []
    try:
        with transaction.atomic():
            logo = (
                CompanyLogo.objects.select_for_update()
                .filter(pk=COMPANY_LOGO_ID)
                .first()
            )
            if logo is None:
                raise CompanyLogoSiteIconBackfillError(
                    SITE_ICON_BACKFILL_IDENTITY_MISSING_MESSAGE
                )
            if not logo.has_logo:
                return SiteIconBackfill(
                    version=None,
                    dry_run=dry_run,
                    changed=False,
                    written=(),
                    would_write=(),
                    reused=(),
                )

            version = CompanyLogoVersion.objects.filter(version=logo.version).first()
            if version is None:
                raise CompanyLogoSiteIconBackfillError(
                    SITE_ICON_BACKFILL_VERSION_MISSING_MESSAGE
                )
            if _has_complete_site_icon_names(logo, version):
                return SiteIconBackfill(
                    version=logo.version,
                    dry_run=dry_run,
                    changed=False,
                    written=(),
                    would_write=(),
                    reused=_current_names(logo),
                )

            payloads = _generate_payloads(logo)
            names = {
                variant: site_icon_backfill_name(
                    token=version.token,
                    variant=variant,
                    content=payloads[variant],
                )
                for variant in SITE_ICON_VARIANTS
            }
            reused, missing = _verify_existing(names, payloads)

            if dry_run:
                return SiteIconBackfill(
                    version=logo.version,
                    dry_run=True,
                    changed=True,
                    written=(),
                    would_write=tuple(
                        missing[variant]
                        for variant in SITE_ICON_VARIANTS
                        if variant in missing
                    ),
                    reused=tuple(reused),
                )

            if missing:
                written = _write_missing(missing, payloads)
            _persist_names(version, names)

            return SiteIconBackfill(
                version=logo.version,
                dry_run=False,
                changed=True,
                written=tuple(written),
                would_write=(),
                reused=tuple(reused),
            )
    except DatabaseError:
        # The transaction rolled back, so the singleton still names the previous
        # files. Remove only what this run wrote; if cleanup fails, the files
        # stay and the next run reuses the same deterministic names.
        _cleanup_written(written)
        raise


def _generate_payloads(logo: CompanyLogo) -> dict[SiteIconVariant, bytes]:
    """Regenerate the three variants from the locked identity's master.

    Raises:
        CompanyLogoSiteIconBackfillError: If the master cannot be read, is
            corrupt or does not carry the stored 1024 square shape. The message
            is the command's operator-facing copy, not the upload form's.
    """
    try:
        master = read_company_logo_master(logo)
        processed = process_site_icons(master, shape=cast(LogoShape, logo.shape))
    except (CompanyLogoMasterUnavailableError, InvalidCompanyLogoError) as exc:
        raise CompanyLogoSiteIconBackfillError(
            SITE_ICON_BACKFILL_MASTER_UNAVAILABLE_MESSAGE
        ) from exc
    return {
        "32": processed.site_icon_32,
        "ico": processed.site_icon_ico,
        "apple": processed.apple_touch_icon,
    }


def _verify_existing(
    names: Mapping[SiteIconVariant, str],
    payloads: Mapping[SiteIconVariant, bytes],
) -> tuple[list[str], dict[SiteIconVariant, str]]:
    """Check every deterministic name before writing any of them.

    A name that already carries the expected bytes is reused; a name with
    different bytes aborts the run before the first write, so a collision can
    never leave the other two variants as unreferenced files.

    Raises:
        CompanyLogoSiteIconBackfillError: If an existing file differs from the
            expected payload, the name exists but cannot be read, or the
            storage backend fails.
    """
    reused: list[str] = []
    missing: dict[SiteIconVariant, str] = {}
    for variant in SITE_ICON_VARIANTS:
        name = names[variant]
        existing = _read_existing(name)
        if existing is None:
            missing[variant] = name
        elif existing != payloads[variant]:
            raise CompanyLogoSiteIconBackfillError(SITE_ICON_BACKFILL_COLLISION_MESSAGE)
        else:
            reused.append(name)
    return reused, missing


def _read_existing(name: str) -> bytes | None:
    """Return an existing deterministic file's bytes, or ``None`` if absent.

    Raises:
        CompanyLogoSiteIconBackfillError: If the name exists but cannot be read,
            because its content cannot be verified, or if the storage backend
            itself fails.
    """
    try:
        exists = default_storage.exists(name)
    except Exception as exc:
        # A provider-specific failure while asking whether the name exists is
        # a storage failure, not a collision and not an unreadable file.
        raise CompanyLogoSiteIconBackfillError(
            SITE_ICON_BACKFILL_STORAGE_MESSAGE
        ) from exc
    if not exists:
        return None
    try:
        with default_storage.open(name, "rb") as stored:
            return cast(bytes, stored.read())
    except OSError as exc:
        raise CompanyLogoSiteIconBackfillError(
            SITE_ICON_BACKFILL_UNREADABLE_MESSAGE
        ) from exc
    except Exception as exc:
        # A provider-specific exception is a storage failure for this
        # maintenance door; the command reports it instead of a traceback.
        raise CompanyLogoSiteIconBackfillError(
            SITE_ICON_BACKFILL_STORAGE_MESSAGE
        ) from exc


def _write_missing(
    missing: Mapping[SiteIconVariant, str],
    payloads: Mapping[SiteIconVariant, bytes],
) -> list[str]:
    """Write the deterministic files that were absent, in catalog order.

    Any write failure removes the files this attempt wrote before raising, so a
    partial run never leaves alternatives behind. A backend that returns a
    suffixed name instead of the deterministic one is treated as an integrity
    error: the backfill never stores an alternative name.

    Raises:
        CompanyLogoSiteIconBackfillError: If the backend returns a different
            name than the deterministic one or if a write fails.
    """
    written: list[str] = []
    try:
        for variant in SITE_ICON_VARIANTS:
            name = missing.get(variant)
            if name is None:
                continue
            real_name = default_storage.save(name, ContentFile(payloads[variant]))
            written.append(real_name)
            if real_name != name:
                raise CompanyLogoSiteIconBackfillError(
                    SITE_ICON_BACKFILL_ALTERNATIVE_NAME_MESSAGE
                )
    except CompanyLogoSiteIconBackfillError:
        _cleanup_written(written)
        raise
    except Exception as exc:
        # Storage backends signal failures with their own exception types.
        # Every one of them must trigger the cleanup of this attempt before it
        # becomes the operator-facing storage message; if cleanup also fails,
        # the next run reuses the deterministic names.
        _cleanup_written(written)
        raise CompanyLogoSiteIconBackfillError(
            SITE_ICON_BACKFILL_STORAGE_MESSAGE
        ) from exc
    return written


def _has_complete_site_icon_names(
    logo: CompanyLogo,
    version: CompanyLogoVersion,
) -> bool:
    """Return whether both rows already name the same three Site icons.

    A complete identity is left untouched. That covers a previous committed
    backfill and, deliberately, a logo written by the normal save path: its
    Site icons are already served, and re-pointing it at deterministic names
    would leave the three previous files unreferenced forever (the prune only
    deletes the names a version row still carries and the orphan cleanup only
    removes whole unreferenced token directories). A singleton and a version
    row that disagree are not complete: the two public routes would serve
    different images, so the deterministic rewrite is the repair.

    The check is name-based and deliberately does not probe storage. A complete
    identity whose three files were lost is a storage incident, not a missing
    backfill; the stable route serves the static fallback while that incident is
    investigated, and this command does not rewrite a healthy identity's names.
    """
    current = _current_names(logo)
    stored = (
        version.site_icon_32_name,
        version.site_icon_ico_name,
        version.apple_touch_icon_name,
    )
    return all(current) and all(stored) and current == stored


def _current_names(logo: CompanyLogo) -> tuple[str, ...]:
    """Return the singleton's three stored Site icon names, empty ones included."""
    return (
        logo.site_icon_32.name or "",
        logo.site_icon_ico.name or "",
        logo.apple_touch_icon.name or "",
    )


def _persist_names(
    version: CompanyLogoVersion,
    names: Mapping[SiteIconVariant, str],
) -> None:
    """Write the three names to the singleton and the version row.

    Both updates run in the caller's transaction and touch only the three name
    fields: ``version``, ``created_at``, ``updated_at`` and the audit trail are
    deliberately preserved. The ``select_for_update`` lock is already held.
    """
    CompanyLogo.objects.filter(pk=COMPANY_LOGO_ID).update(
        site_icon_32=names["32"],
        site_icon_ico=names["ico"],
        apple_touch_icon=names["apple"],
    )
    CompanyLogoVersion.objects.filter(pk=version.pk).update(
        site_icon_32_name=names["32"],
        site_icon_ico_name=names["ico"],
        apple_touch_icon_name=names["apple"],
    )


def _cleanup_written(written: list[str]) -> None:
    """Delete only the files this run wrote, tolerating a failed cleanup.

    The backfill contract explicitly accepts a cleanup failure: the files stay
    and the next run reuses their deterministic names instead of generating
    alternatives. A storage exception therefore never masks the original
    database or storage failure.
    """
    for name in written:
        with contextlib.suppress(Exception):
            default_storage.delete(name)
