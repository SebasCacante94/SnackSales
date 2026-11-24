"""Retention pruning and orphan cleanup for stored logo versions (ticket 06).

Two maintenance doors end a stored version's life. The prune runs from a
successful save and from a successful removal through ``transaction.on_commit``
and deletes only versions older than the 395-day window whose six files are
gone; a failed file deletion keeps the row so a later save retries. The orphan
command is manual, holds the singleton lock and refuses to delete anything when
the storage cannot list its contents or the references cannot be verified.

The public URL behaviour is pinned where it changes: a retained version keeps
serving 200 inside its window, and a pruned version answers the uncacheable
404.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import pytest
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.company.exceptions import CompanyLogoOrphanCleanupError
from apps.company.models import COMPANY_LOGO_ID, CompanyLogo, CompanyLogoVersion
from apps.company.pruning import (
    LOGO_STORAGE_ROOT,
    cleanup_company_logo_orphans,
    prune_company_logo_versions,
)
from apps.company.retention import LOGO_RETENTION_DAYS
from apps.company.services import (
    change_company_logo_shape,
    remove_company_logo,
    set_company_logo,
)
from apps.company.tests.images import logo_upload
from apps.company.tests.support import administrator, stored_logo

pytestmark = pytest.mark.django_db


def _age_version(version: int, *, days: int, now: datetime) -> None:
    """Move one stored version's ``created_at`` to ``days`` before ``now``."""
    CompanyLogoVersion.objects.filter(version=version).update(
        created_at=now - timedelta(days=days)
    )


def _version_names(version: int) -> tuple[str, ...]:
    """Return the six real storage names of one version row."""
    stored = CompanyLogoVersion.objects.get(version=version)
    return (
        stored.master_name,
        stored.display_name,
        stored.small_name,
        stored.site_icon_32_name,
        stored.site_icon_ico_name,
        stored.apple_touch_icon_name,
    )


def _orphan_token(token: uuid.UUID) -> tuple[str, ...]:
    """Write the six files of an unreferenced token directory."""
    # The orphan cleanup deletes whole token directories, so the number of
    # files is illustrative; the six names mirror a real failed attempt.
    names: list[str] = []
    for variant in (
        "master.png",
        "display.png",
        "small.png",
        "site_icon_32.png",
        "site_icon.ico",
        "apple_touch_icon.png",
    ):
        names.append(
            default_storage.save(
                f"{LOGO_STORAGE_ROOT}/{token}/{variant}",
                ContentFile(b"unreferenced attempt"),
            )
        )
    return tuple(names)


def _token_path(media_root: Path, token: object) -> Path:
    """Return the local path of one token directory."""
    return media_root / LOGO_STORAGE_ROOT / str(token)


class TestPruneCompanyLogoVersions:
    """Only versions past retention lose their files and their row."""

    def test_when_version_is_past_retention_should_delete_its_row_and_files(
        self, media_root: Path
    ) -> None:
        set_company_logo(actor=administrator(), image=logo_upload(size=1024))
        second = set_company_logo(actor=administrator(), image=logo_upload(size=512))
        second.refresh_from_db()
        old_names = _version_names(1)
        now = timezone.now()
        _age_version(1, days=LOGO_RETENTION_DAYS + 1, now=now)

        deleted = prune_company_logo_versions(now=now)

        assert deleted == 1
        assert not CompanyLogoVersion.objects.filter(version=1).exists()
        for name in old_names:
            assert not default_storage.exists(name)
        assert CompanyLogoVersion.objects.filter(version=2).exists()
        for current_name in (
            second.master.name,
            second.display.name,
            second.small.name,
            second.site_icon_32.name,
            second.site_icon_ico.name,
            second.apple_touch_icon.name,
        ):
            assert current_name
            assert default_storage.exists(current_name)

    def test_when_version_is_inside_retention_should_keep_it(
        self, media_root: Path
    ) -> None:
        stored_logo()
        now = timezone.now()
        _age_version(1, days=LOGO_RETENTION_DAYS - 1, now=now)

        assert prune_company_logo_versions(now=now) == 0

        assert CompanyLogoVersion.objects.filter(version=1).exists()
        for name in _version_names(1):
            assert default_storage.exists(name)

    def test_when_version_is_exactly_at_retention_should_keep_it(
        self, media_root: Path
    ) -> None:
        """The prune deletes versions *older* than the window, never at it."""
        stored_logo()
        now = timezone.now()
        _age_version(1, days=LOGO_RETENTION_DAYS, now=now)

        assert prune_company_logo_versions(now=now) == 0
        assert CompanyLogoVersion.objects.filter(version=1).exists()

    def test_when_current_version_is_expired_should_never_delete_it(
        self, media_root: Path
    ) -> None:
        stored_logo()
        now = timezone.now()
        _age_version(1, days=LOGO_RETENTION_DAYS + 10, now=now)

        assert prune_company_logo_versions(now=now) == 0

        assert CompanyLogoVersion.objects.filter(version=1).exists()
        for name in _version_names(1):
            assert default_storage.exists(name)

    def test_when_a_file_deletion_fails_should_keep_the_row_and_retry(
        self, media_root: Path
    ) -> None:
        set_company_logo(actor=administrator(), image=logo_upload(size=1024))
        set_company_logo(actor=administrator(), image=logo_upload(size=512))
        stored = CompanyLogoVersion.objects.get(version=1)
        now = timezone.now()
        _age_version(1, days=LOGO_RETENTION_DAYS + 2, now=now)
        real_delete = default_storage.delete
        remaining_failures = 1

        def flaky_delete(name: str) -> None:
            nonlocal remaining_failures
            if name == stored.display_name and remaining_failures:
                remaining_failures -= 1
                raise OSError("the file is locked")
            real_delete(name)

        with patch.object(default_storage, "delete", side_effect=flaky_delete):
            assert prune_company_logo_versions(now=now) == 0

        assert CompanyLogoVersion.objects.filter(version=1).exists()
        assert not default_storage.exists(stored.master_name)
        assert default_storage.exists(stored.display_name)
        assert not default_storage.exists(stored.small_name)

        with patch.object(default_storage, "delete", side_effect=flaky_delete):
            assert prune_company_logo_versions(now=now) == 1

        assert not CompanyLogoVersion.objects.filter(version=1).exists()
        assert not default_storage.exists(stored.display_name)
        assert CompanyLogoVersion.objects.filter(version=2).exists()

    def test_when_a_site_icon_deletion_fails_should_keep_the_row_and_retry(
        self, media_root: Path
    ) -> None:
        set_company_logo(actor=administrator(), image=logo_upload(size=1024))
        set_company_logo(actor=administrator(), image=logo_upload(size=512))
        stored = CompanyLogoVersion.objects.get(version=1)
        now = timezone.now()
        _age_version(1, days=LOGO_RETENTION_DAYS + 2, now=now)
        real_delete = default_storage.delete
        remaining_failures = 1

        def flaky_delete(name: str) -> None:
            nonlocal remaining_failures
            if name == stored.site_icon_ico_name and remaining_failures:
                remaining_failures -= 1
                raise OSError("the file is locked")
            real_delete(name)

        with patch.object(default_storage, "delete", side_effect=flaky_delete):
            assert prune_company_logo_versions(now=now) == 0

        assert CompanyLogoVersion.objects.filter(version=1).exists()
        assert default_storage.exists(stored.site_icon_ico_name)

        with patch.object(default_storage, "delete", side_effect=flaky_delete):
            assert prune_company_logo_versions(now=now) == 1

        assert not CompanyLogoVersion.objects.filter(version=1).exists()
        assert not default_storage.exists(stored.site_icon_ico_name)

    def test_when_files_are_already_gone_should_delete_the_row(
        self, media_root: Path
    ) -> None:
        set_company_logo(actor=administrator(), image=logo_upload(size=1024))
        set_company_logo(actor=administrator(), image=logo_upload(size=512))
        now = timezone.now()
        _age_version(1, days=LOGO_RETENTION_DAYS + 5, now=now)

        with patch.object(
            default_storage,
            "delete",
            side_effect=FileNotFoundError("already removed"),
        ):
            assert prune_company_logo_versions(now=now) == 1

        assert not CompanyLogoVersion.objects.filter(version=1).exists()

    def test_when_a_pruned_version_should_leave_the_audit_trail_untouched(
        self, media_root: Path
    ) -> None:
        set_company_logo(actor=administrator(), image=logo_upload(size=1024))
        set_company_logo(actor=administrator(), image=logo_upload(size=512))
        audit_before = list(
            AuditLog.objects.filter(
                action=AuditLog.Action.COMPANY_LOGO_UPDATED
            ).values_list("id", "field", "old_value", "new_value")
        )
        now = timezone.now()
        _age_version(1, days=LOGO_RETENTION_DAYS + 3, now=now)

        prune_company_logo_versions(now=now)

        audit_after = list(
            AuditLog.objects.filter(
                action=AuditLog.Action.COMPANY_LOGO_UPDATED
            ).values_list("id", "field", "old_value", "new_value")
        )
        assert audit_after == audit_before
        assert len(audit_after) == 2

    def test_when_singleton_row_is_missing_should_prune_nothing(
        self, media_root: Path
    ) -> None:
        """Without the singleton the current version cannot be excluded."""
        set_company_logo(actor=administrator(), image=logo_upload(size=1024))
        set_company_logo(actor=administrator(), image=logo_upload(size=512))
        now = timezone.now()
        _age_version(1, days=LOGO_RETENTION_DAYS + 4, now=now)
        CompanyLogo.objects.filter(pk=COMPANY_LOGO_ID).delete()

        assert prune_company_logo_versions(now=now) == 0
        assert CompanyLogoVersion.objects.filter(version=1).exists()


class TestPruneAfterWrite:
    """Both successful write doors schedule the prune after their commit."""

    def test_when_a_logo_is_saved_should_prune_expired_versions_on_commit(
        self, media_root: Path
    ) -> None:
        set_company_logo(actor=administrator(), image=logo_upload(size=1024))
        now = timezone.now()
        _age_version(1, days=LOGO_RETENTION_DAYS + 1, now=now)

        with TestCase.captureOnCommitCallbacks(execute=True):
            set_company_logo(actor=administrator(), image=logo_upload(size=512))

        assert not CompanyLogoVersion.objects.filter(version=1).exists()
        assert CompanyLogoVersion.objects.filter(version=2).exists()

    def test_when_shape_change_is_a_noop_should_not_schedule_a_prune(
        self, media_root: Path
    ) -> None:
        admin = administrator()
        set_company_logo(actor=admin, image=logo_upload(size=1024))
        set_company_logo(actor=admin, image=logo_upload(size=512))
        now = timezone.now()
        _age_version(1, days=LOGO_RETENTION_DAYS + 1, now=now)

        with TestCase.captureOnCommitCallbacks(execute=True):
            result = change_company_logo_shape(
                actor=admin,
                shape="circle",
                expected_version=2,
            )

        assert result.changed is False
        assert CompanyLogoVersion.objects.filter(version=1).exists()

    def test_when_removal_is_a_noop_should_not_schedule_a_prune(
        self, media_root: Path
    ) -> None:
        set_company_logo(actor=administrator(), image=logo_upload(size=1024))
        remove_company_logo(actor=administrator())
        now = timezone.now()
        _age_version(1, days=LOGO_RETENTION_DAYS + 1, now=now)

        with TestCase.captureOnCommitCallbacks(execute=True):
            result = remove_company_logo(actor=administrator())

        assert result.changed is False
        assert CompanyLogoVersion.objects.filter(version=1).exists()

    def test_when_a_prune_fails_should_retry_on_the_next_save(
        self, media_root: Path
    ) -> None:
        set_company_logo(actor=administrator(), image=logo_upload(size=1024))
        now = timezone.now()
        _age_version(1, days=LOGO_RETENTION_DAYS + 1, now=now)
        stored = CompanyLogoVersion.objects.get(version=1)
        real_delete = default_storage.delete

        def locked_display(name: str) -> None:
            if name == stored.display_name:
                raise OSError("the file is locked")
            real_delete(name)

        with (
            patch.object(default_storage, "delete", side_effect=locked_display),
            TestCase.captureOnCommitCallbacks(execute=True),
        ):
            set_company_logo(actor=administrator(), image=logo_upload(size=512))

        assert CompanyLogoVersion.objects.filter(version=1).exists()
        assert default_storage.exists(stored.display_name)

        with TestCase.captureOnCommitCallbacks(execute=True):
            set_company_logo(actor=administrator(), image=logo_upload(size=512))

        assert not CompanyLogoVersion.objects.filter(version=1).exists()
        assert not default_storage.exists(stored.display_name)

    def test_when_logo_is_removed_should_prune_on_commit(
        self, media_root: Path
    ) -> None:
        stored_logo()
        now = timezone.now()
        _age_version(1, days=LOGO_RETENTION_DAYS + 1, now=now)

        with TestCase.captureOnCommitCallbacks(execute=True):
            remove_company_logo(actor=administrator())

        assert not CompanyLogoVersion.objects.filter(version=1).exists()

    def test_when_removal_is_inside_retention_should_retain_versions_and_url(
        self, media_root: Path
    ) -> None:
        stored_logo()

        with TestCase.captureOnCommitCallbacks(execute=True):
            remove_company_logo(actor=administrator())

        stored = CompanyLogoVersion.objects.get(version=1)
        for name in (
            stored.master_name,
            stored.display_name,
            stored.small_name,
            stored.site_icon_32_name,
            stored.site_icon_ico_name,
            stored.apple_touch_icon_name,
        ):
            assert default_storage.exists(name)
        response = Client().get(reverse("company:logo", args=[1, "display"]))
        assert response.status_code == 200

    def test_when_a_pruned_version_url_is_requested_should_answer_no_store_404(
        self, media_root: Path
    ) -> None:
        stored_logo()
        now = timezone.now()
        _age_version(1, days=LOGO_RETENTION_DAYS + 1, now=now)
        with TestCase.captureOnCommitCallbacks(execute=True):
            remove_company_logo(actor=administrator())

        response = Client().get(reverse("company:logo", args=[1, "display"]))

        assert response.status_code == 404
        assert response["Cache-Control"] == "no-store"


class TestCleanupCompanyLogoOrphans:
    """Only unreferenced token directories are deleted, and only when safe."""

    def test_when_there_is_no_logo_should_clean_only_orphans(
        self, media_root: Path
    ) -> None:
        orphan = uuid.uuid4()
        orphan_names = _orphan_token(orphan)

        result = cleanup_company_logo_orphans()

        assert result.deleted == (str(orphan),)
        assert result.kept == ()
        for name in orphan_names:
            assert not default_storage.exists(name)

    def test_when_logo_root_does_not_exist_should_report_no_tokens(
        self, media_root: Path
    ) -> None:
        result = cleanup_company_logo_orphans()

        assert result.orphans == ()
        assert result.deleted == ()
        assert not (media_root / LOGO_STORAGE_ROOT).exists()

    def test_when_singleton_row_is_missing_should_abort(self, media_root: Path) -> None:
        orphan = uuid.uuid4()
        _orphan_token(orphan)
        CompanyLogo.objects.filter(pk=COMPANY_LOGO_ID).delete()

        with pytest.raises(CompanyLogoOrphanCleanupError):
            cleanup_company_logo_orphans()

        assert _token_path(media_root, orphan).is_dir()

    def test_when_token_directory_has_a_subdirectory_should_keep_it(
        self, media_root: Path
    ) -> None:
        stored_logo()
        orphan = uuid.uuid4()
        nested = _token_path(media_root, orphan) / "anidado"
        nested.mkdir(parents=True)
        note = nested / "nota.txt"
        note.write_text("conservar", encoding="utf-8")

        result = cleanup_company_logo_orphans()

        assert result.failed == (str(orphan),)
        assert note.read_text(encoding="utf-8") == "conservar"

    def test_when_token_is_unreferenced_should_delete_only_it(
        self, media_root: Path
    ) -> None:
        stored_logo()
        referenced = CompanyLogoVersion.objects.get(version=1)
        orphan = uuid.uuid4()
        orphan_names = _orphan_token(orphan)

        result = cleanup_company_logo_orphans()

        assert result.deleted == (str(orphan),)
        assert result.kept == (str(referenced.token),)
        assert not _token_path(media_root, orphan).exists()
        for name in orphan_names:
            assert not default_storage.exists(name)
        assert _token_path(media_root, referenced.token).is_dir()
        assert default_storage.exists(referenced.master_name)

    def test_when_version_predates_site_icons_should_refuse_to_clean(
        self, media_root: Path
    ) -> None:
        """Section 8.6 requires all six names; a legacy row is unverifiable."""
        stored_logo()
        CompanyLogo.objects.filter(pk=COMPANY_LOGO_ID).update(
            site_icon_32="",
            site_icon_ico="",
            apple_touch_icon="",
        )
        CompanyLogoVersion.objects.filter(version=1).update(
            site_icon_32_name="",
            site_icon_ico_name="",
            apple_touch_icon_name="",
        )
        referenced = CompanyLogoVersion.objects.get(version=1)
        orphan = uuid.uuid4()
        orphan_names = _orphan_token(orphan)

        with pytest.raises(CompanyLogoOrphanCleanupError):
            cleanup_company_logo_orphans()

        assert _token_path(media_root, orphan).is_dir()
        for name in orphan_names:
            assert default_storage.exists(name)
        assert default_storage.exists(referenced.master_name)

    def test_when_dry_run_should_report_without_deleting(
        self, media_root: Path
    ) -> None:
        stored_logo()
        referenced = CompanyLogoVersion.objects.get(version=1)
        orphan = uuid.uuid4()
        orphan_names = _orphan_token(orphan)

        result = cleanup_company_logo_orphans(dry_run=True)

        assert result.dry_run is True
        assert result.orphans == (str(orphan),)
        assert result.deleted == ()
        assert result.kept == (str(referenced.token),)
        for name in orphan_names:
            assert default_storage.exists(name)

    def test_when_directory_is_not_a_token_should_skip_it(
        self, media_root: Path
    ) -> None:
        stored_logo()
        stray = media_root / LOGO_STORAGE_ROOT / "exports"
        stray.mkdir(parents=True)
        note = stray / "nota.txt"
        note.write_text("conservar", encoding="utf-8")

        result = cleanup_company_logo_orphans()

        assert "exports" in result.skipped
        assert note.read_text(encoding="utf-8") == "conservar"

    def test_when_a_deletion_fails_should_keep_the_token_and_report_it(
        self, media_root: Path
    ) -> None:
        stored_logo()
        orphan = uuid.uuid4()
        _orphan_token(orphan)

        with patch.object(
            default_storage,
            "delete",
            side_effect=OSError("the file is locked"),
        ):
            result = cleanup_company_logo_orphans()

        assert result.deleted == ()
        assert result.failed == (str(orphan),)
        assert _token_path(media_root, orphan).is_dir()

    def test_when_backend_cannot_list_should_fail_without_deleting(
        self, media_root: Path
    ) -> None:
        stored_logo()
        orphan = uuid.uuid4()
        orphan_names = _orphan_token(orphan)

        with (
            patch.object(
                default_storage,
                "listdir",
                side_effect=NotImplementedError("listing is not supported"),
            ),
            pytest.raises(CompanyLogoOrphanCleanupError),
        ):
            cleanup_company_logo_orphans()

        for name in orphan_names:
            assert default_storage.exists(name)
        assert _token_path(media_root, orphan).is_dir()

    def test_when_current_version_row_is_missing_should_fail_without_deleting(
        self, media_root: Path
    ) -> None:
        stored_logo()
        orphan = uuid.uuid4()
        orphan_names = _orphan_token(orphan)
        CompanyLogoVersion.objects.filter(version=1).delete()

        with pytest.raises(CompanyLogoOrphanCleanupError):
            cleanup_company_logo_orphans()

        for name in orphan_names:
            assert default_storage.exists(name)

    def test_when_references_cannot_be_verified_should_fail_without_deleting(
        self, media_root: Path
    ) -> None:
        stored_logo()
        orphan = uuid.uuid4()
        orphan_names = _orphan_token(orphan)
        CompanyLogoVersion.objects.filter(version=1).update(
            master_name=f"{LOGO_STORAGE_ROOT}/another/master.png"
        )

        with pytest.raises(CompanyLogoOrphanCleanupError):
            cleanup_company_logo_orphans()

        for name in orphan_names:
            assert default_storage.exists(name)
        assert _token_path(media_root, orphan).is_dir()

    def test_when_a_site_icon_reference_is_outside_the_token_should_abort(
        self, media_root: Path
    ) -> None:
        """The derived names are part of the six-reference check."""
        stored_logo()
        orphan = uuid.uuid4()
        orphan_names = _orphan_token(orphan)
        CompanyLogoVersion.objects.filter(version=1).update(
            site_icon_ico_name=f"{LOGO_STORAGE_ROOT}/another/icon.ico"
        )

        with pytest.raises(CompanyLogoOrphanCleanupError):
            cleanup_company_logo_orphans()

        for name in orphan_names:
            assert default_storage.exists(name)
        assert _token_path(media_root, orphan).is_dir()


class TestCleanupCommand:
    """The manual command is the operator-facing wrapper around the cleanup."""

    def test_when_orphans_exist_should_delete_and_report(
        self, media_root: Path
    ) -> None:
        stored_logo()
        orphan = uuid.uuid4()
        _orphan_token(orphan)
        output = StringIO()

        call_command("cleanup_company_logo_orphans", stdout=output)

        assert not _token_path(media_root, orphan).exists()
        assert "Tokens huérfanos eliminados: 1" in output.getvalue()

    def test_when_dry_run_is_requested_should_delete_nothing(
        self, media_root: Path
    ) -> None:
        stored_logo()
        orphan = uuid.uuid4()
        orphan_names = _orphan_token(orphan)
        output = StringIO()

        call_command("cleanup_company_logo_orphans", "--dry-run", stdout=output)

        assert "simulación" in output.getvalue().lower()
        for name in orphan_names:
            assert default_storage.exists(name)

    def test_when_backend_cannot_list_should_raise_command_error(
        self, media_root: Path
    ) -> None:
        stored_logo()
        orphan = uuid.uuid4()
        orphan_names = _orphan_token(orphan)

        with (
            patch.object(
                default_storage,
                "listdir",
                side_effect=NotImplementedError("listing is not supported"),
            ),
            pytest.raises(CommandError),
        ):
            call_command("cleanup_company_logo_orphans")

        for name in orphan_names:
            assert default_storage.exists(name)
