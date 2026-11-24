"""Retention pruning and orphan cleanup for stored logo versions (ADR 0019).

The singleton's write paths keep every stored version inside its retention
window, so a page already loaded can still fetch the image its HTML points at.
This module owns the two maintenance doors that end that promise:

- :func:`prune_company_logo_versions` deletes the versions older than the
  395-day window together with their six stored files - the three logo
  variants and the three derived Site icons. It runs from a successful save and
  from a successful removal through ``transaction.on_commit``. The current
  version is never touched, a missing file counts as already deleted, and a
  version whose file deletion genuinely fails keeps its row so the next save
  retries it.
- :func:`cleanup_company_logo_orphans` removes token directories no version row
  references - the residue of a database failure after the files were written.
  It is a manual recovery command, holds the singleton lock, and refuses to
  delete anything when the storage cannot list its contents or when the stored
  references cannot be verified.

Both live beside ``retention.py`` rather than in ``services.py``: they are
offline maintenance, and they never write the singleton, the version row of a
live save, or the audit trail.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from django.core.files.storage import default_storage
from django.db import transaction
from django.utils import timezone

from apps.company.exceptions import (
    LOGO_LISTING_UNAVAILABLE_MESSAGE,
    LOGO_REFERENCES_UNVERIFIABLE_MESSAGE,
    CompanyLogoOrphanCleanupError,
)
from apps.company.models import (
    COMPANY_LOGO_ID,
    CompanyLogo,
    CompanyLogoVersion,
)
from apps.company.retention import LOGO_RETENTION_DAYS

#: The storage prefix every attempt and therefore every token directory uses.
LOGO_STORAGE_ROOT = "company/logo"


@dataclass(frozen=True, slots=True)
class OrphanCleanup:
    """What one orphan-cleanup run found, decided and deleted.

    The command prints these lists and the tests assert them; no caller should
    re-derive the sets from a second storage listing.

    Attributes:
        orphans: Unreferenced token directories detected in this run.
        deleted: Token directories actually deleted (empty on a dry run).
        kept: Token directories referenced by a stored version.
        skipped: Entries that are not token directories and were left alone.
        failed: Orphan directories whose deletion failed and were kept for a
            later run.
        dry_run: Whether the run only reported what it would delete.
    """

    orphans: tuple[str, ...]
    deleted: tuple[str, ...]
    kept: tuple[str, ...]
    skipped: tuple[str, ...]
    failed: tuple[str, ...]
    dry_run: bool


def prune_company_logo_versions(*, now: datetime | None = None) -> int:
    """Delete the versions older than the retention window.

    The prune is deliberately conservative. It never touches the singleton's
    current version, it tolerates files that are already gone, and it keeps a
    version's row and names when any of its stored files cannot be deleted, so
    a later successful save retries the cleanup. Audit rows are never deleted.

    Args:
        now: The instant the retention threshold is computed from; defaults to
            ``timezone.now()``. Tests pass it to pin the boundary.

    Returns:
        How many version rows were deleted. Zero also covers a missing
        singleton row: without it the current version cannot be excluded, so
        nothing is deleted.
    """
    current_version = (
        CompanyLogo.objects.filter(pk=COMPANY_LOGO_ID)
        .values_list("version", flat=True)
        .first()
    )
    if current_version is None:
        return 0

    current_time = now if now is not None else timezone.now()
    cutoff = current_time - timedelta(days=LOGO_RETENTION_DAYS)
    expired = CompanyLogoVersion.objects.filter(created_at__lt=cutoff).exclude(
        version=current_version
    )

    deleted = 0
    for stored in expired:
        if _delete_version_files(stored):
            stored.delete()
            deleted += 1
    return deleted


def cleanup_company_logo_orphans(*, dry_run: bool = False) -> OrphanCleanup:
    """Delete the token directories no version row references.

    The singleton row is locked for the whole run so the cleanup never competes
    with a save in progress. Before listing or deleting anything, the current
    identity and every stored version are checked to point inside their own
    token directory: a missing current version row, a name outside its token,
    or a storage backend that cannot list is an unsafe state, and the run
    aborts with nothing deleted.

    Args:
        dry_run: When true, report the orphan tokens without deleting them.

    Returns:
        The detected, deleted, kept, skipped and failed token directories.

    Raises:
        CompanyLogoOrphanCleanupError: If the singleton is missing, the
            references cannot be verified, or the storage cannot list the logo
            root.
    """
    with transaction.atomic():
        logo = (
            CompanyLogo.objects.select_for_update().filter(pk=COMPANY_LOGO_ID).first()
        )
        if logo is None:
            raise CompanyLogoOrphanCleanupError(LOGO_REFERENCES_UNVERIFIABLE_MESSAGE)

        stored_versions = list(CompanyLogoVersion.objects.all())
        _verify_references(logo, stored_versions)
        directories = _list_logo_directories()

        referenced = {stored.token for stored in stored_versions}
        orphans: list[str] = []
        kept: list[str] = []
        skipped: list[str] = []
        for directory in sorted(directories):
            token = _parse_token(directory)
            if token is None:
                skipped.append(directory)
            elif token in referenced:
                kept.append(directory)
            else:
                orphans.append(directory)

        deleted: list[str] = []
        failed: list[str] = []
        if not dry_run:
            for directory in orphans:
                if _delete_token_directory(directory):
                    deleted.append(directory)
                else:
                    failed.append(directory)

        return OrphanCleanup(
            orphans=tuple(orphans),
            deleted=tuple(deleted),
            kept=tuple(kept),
            skipped=tuple(skipped),
            failed=tuple(failed),
            dry_run=dry_run,
        )


def _verify_references(
    logo: CompanyLogo,
    stored_versions: Sequence[CompanyLogoVersion],
) -> None:
    """Check that every stored name lives under its own token directory.

    The cleanup deletes directories, so a row whose names point elsewhere would
    make the directory mapping a guess. The current identity adds a second
    check: its version row must exist and carry the same token directory.

    Raises:
        CompanyLogoOrphanCleanupError: If any reference cannot be verified.
    """
    for stored in stored_versions:
        if not _names_live_under(stored.token, *_version_names(stored)):
            raise CompanyLogoOrphanCleanupError(LOGO_REFERENCES_UNVERIFIABLE_MESSAGE)

    current_names = _current_names(logo)
    if not current_names:
        return
    current = next(
        (stored for stored in stored_versions if stored.version == logo.version),
        None,
    )
    if current is None or not _names_live_under(current.token, *current_names):
        raise CompanyLogoOrphanCleanupError(LOGO_REFERENCES_UNVERIFIABLE_MESSAGE)


def _version_names(stored: CompanyLogoVersion) -> tuple[str, ...]:
    """Return every stored name of one version, in a stable order.

    The reference check requires all six names (``docs/ui-specs/
    company-identity.md`` section 8.6): a version written before ADR 0022 has
    empty Site icon names and is therefore unverifiable for the cleanup. The
    manual door stays closed for that row until it is backfilled or pruned,
    instead of guessing that an empty name is safe.
    """
    return (
        stored.master_name,
        stored.display_name,
        stored.small_name,
        stored.site_icon_32_name,
        stored.site_icon_ico_name,
        stored.apple_touch_icon_name,
    )


def _current_names(logo: CompanyLogo) -> tuple[str, ...]:
    """Return every stored name of the current identity, or none if empty.

    An identity with no stored name at all returns an empty tuple (the
    documented no-logo state). Any other state returns all six names, so a
    partial identity fails the reference check rather than being treated as
    safe.
    """
    names = (
        logo.master.name or "",
        logo.display.name or "",
        logo.small.name or "",
        logo.site_icon_32.name or "",
        logo.site_icon_ico.name or "",
        logo.apple_touch_icon.name or "",
    )
    return names if any(names) else ()


def _names_live_under(token: UUID, *names: str) -> bool:
    """Return whether every given name is stored inside ``token``.

    An empty name never starts with the token prefix, so a row missing any of
    its six references fails the check.
    """
    prefix = f"{LOGO_STORAGE_ROOT}/{token}/"
    return all(name.startswith(prefix) for name in names)


def _list_logo_directories() -> list[str]:
    """List the token directories, or abort before any deletion.

    A brand new deployment has no logo root yet; that is an empty result, not
    a failure. A backend without a working listing mechanism, or one whose
    listing fails, is the documented unsafe case.

    Raises:
        CompanyLogoOrphanCleanupError: If the storage cannot list the root.
    """
    try:
        directories, _files = default_storage.listdir(LOGO_STORAGE_ROOT)
    except FileNotFoundError:
        return []
    except Exception as exc:
        # A backend without listdir, a provider-specific listing error and a
        # local I/O failure are all the same unsafe state here: nothing has
        # been deleted yet, so the run aborts through the documented refusal.
        raise CompanyLogoOrphanCleanupError(LOGO_LISTING_UNAVAILABLE_MESSAGE) from exc
    return directories


def _parse_token(directory: str) -> UUID | None:
    """Return the token a directory name encodes, or ``None`` if it is not one."""
    try:
        return UUID(directory)
    except ValueError:
        return None


def _delete_stored_name(name: str) -> bool:
    """Delete one stored name and report whether it is gone.

    A name that no longer exists counts as deleted, so a retry after a partial
    cleanup succeeds on the files already removed. Any other failure - a
    backend-specific refusal included - returns ``False`` and leaves the
    caller's row or directory for a later attempt.
    """
    try:
        default_storage.delete(name)
    except FileNotFoundError:
        return True
    except Exception:
        # Storage backends signal a refusal with their own exception type. The
        # broad catch is deliberate: an expired version keeps its row and an
        # orphan token keeps its files for the next run.
        return False
    return True


def _delete_version_files(stored: CompanyLogoVersion) -> bool:
    """Delete a version's six files and report whether all are gone.

    Every non-empty name is attempted even after a failure, so a retry only
    has to remove the files that are actually left. An empty name references no
    file and is skipped instead of being passed to the storage backend.
    """
    failed = False
    for name in _version_names(stored):
        if name and not _delete_stored_name(name):
            failed = True
    return not failed


def _delete_token_directory(directory: str) -> bool:
    """Delete one unreferenced token directory and report whether it is gone.

    Only the files directly inside the token directory are removed; an
    unexpected nested structure fails the directory closed and keeps it for
    inspection rather than deleting unknown content.
    """
    path = f"{LOGO_STORAGE_ROOT}/{directory}"
    try:
        subdirectories, files = default_storage.listdir(path)
    except Exception:
        # The root listing already worked, so a failure here is a per-token
        # storage problem; the token is kept and reported for a later run.
        return False
    if subdirectories:
        return False
    if not all(_delete_stored_name(f"{path}/{name}") for name in files):
        return False
    return _delete_stored_name(path)
