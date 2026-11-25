"""Site icon backfill for logos stored before ADR 0022 (ticket 04).

The command repairs a legacy logo without re-uploading the image: it reads the
current master and shape, regenerates the three variants, and adds their
deterministic names to the current version. The tests pin the maintenance
contract: the version, dates and audit trail are preserved; a repeated run is a
no-op; a matching file is reused; a different file at a deterministic name is
an integrity error; a database failure cleans up only what the run wrote, and a
failed cleanup is recovered by the next run. The before/after stable route
proves the visible effect: the monogram before, the real Site icon after.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from io import BytesIO, StringIO
from typing import Any, cast
from unittest.mock import patch

import pytest
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError
from django.test import Client
from django.urls import reverse
from PIL import Image

from apps.audit.models import AuditLog
from apps.company.backfill import (
    SiteIconBackfill,
    backfill_company_logo_site_icons,
    site_icon_backfill_name,
)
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
)
from apps.company.images import process_site_icons
from apps.company.models import COMPANY_LOGO_ID, CompanyLogo, CompanyLogoVersion
from apps.company.pruning import LOGO_STORAGE_ROOT
from apps.company.shapes import LogoShape
from apps.company.site_icons import SITE_ICON_VARIANTS, SiteIconVariant
from apps.company.tests.images import stored_bytes
from apps.company.tests.support import stored_logo

pytestmark = pytest.mark.django_db


def _legacy_logo(*, shape: LogoShape = "circle") -> CompanyLogo:
    """Return a stored logo whose version predates the derived Site icons.

    The normal save writes six files. A real legacy version has only the three
    core logo files, so the simulation clears the singleton and the version row
    and removes the three derived files: the token directory then looks exactly
    like a logo stored before ADR 0022.
    """
    logo = stored_logo(shape=shape)
    old_site_icons = (
        logo.site_icon_32.name,
        logo.site_icon_ico.name,
        logo.apple_touch_icon.name,
    )
    CompanyLogo.objects.filter(pk=COMPANY_LOGO_ID).update(
        site_icon_32="",
        site_icon_ico="",
        apple_touch_icon="",
    )
    CompanyLogoVersion.objects.filter(version=logo.version).update(
        site_icon_32_name="",
        site_icon_ico_name="",
        apple_touch_icon_name="",
    )
    for name in old_site_icons:
        if name:
            default_storage.delete(name)
    logo.refresh_from_db()
    return logo


def _expected_payloads(logo: CompanyLogo) -> dict[SiteIconVariant, bytes]:
    """Return the three variants the normal write path would generate."""
    with default_storage.open(logo.master.name, "rb") as stored:
        master = stored.read()
    processed = process_site_icons(master, shape=cast(LogoShape, logo.shape))
    return {
        "32": processed.site_icon_32,
        "ico": processed.site_icon_ico,
        "apple": processed.apple_touch_icon,
    }


def _expected_names(logo: CompanyLogo) -> dict[SiteIconVariant, str]:
    """Return the deterministic names of the expected payloads."""
    version = CompanyLogoVersion.objects.get(version=logo.version)
    return {
        variant: site_icon_backfill_name(
            token=version.token,
            variant=variant,
            content=content,
        )
        for variant, content in _expected_payloads(logo).items()
    }


def _current_names(logo: CompanyLogo) -> tuple[str, str, str]:
    """Return the three Site icon names on the singleton."""
    logo.refresh_from_db()
    return (
        logo.site_icon_32.name or "",
        logo.site_icon_ico.name or "",
        logo.apple_touch_icon.name or "",
    )


def _version_names(version: int) -> tuple[str, str, str]:
    """Return the three Site icon names on one version row."""
    stored = CompanyLogoVersion.objects.get(version=version)
    return (
        stored.site_icon_32_name,
        stored.site_icon_ico_name,
        stored.apple_touch_icon_name,
    )


def _token_files(logo: CompanyLogo) -> tuple[str, ...]:
    """Return the files directly inside the current version token directory."""
    version = CompanyLogoVersion.objects.get(version=logo.version)
    subdirectories, files = default_storage.listdir(
        f"{LOGO_STORAGE_ROOT}/{version.token}"
    )
    assert subdirectories == []
    return tuple(sorted(files))


def _names_in_catalog_order(names: dict[SiteIconVariant, str]) -> tuple[str, ...]:
    """Return a variant-name mapping as the tuple the result reports."""
    return tuple(names[variant] for variant in SITE_ICON_VARIANTS)


class TestSiteIconBackfill:
    """A legacy logo gains the three variants without changing its identity."""

    def test_when_logo_predates_site_icons_should_write_the_three_names(
        self,
    ) -> None:
        logo = _legacy_logo(shape="rounded")
        version = CompanyLogoVersion.objects.get(version=logo.version)
        created_at = version.created_at
        updated_at = logo.updated_at
        audit_rows = AuditLog.objects.count()
        expected_names = _expected_names(logo)
        expected_payloads = _expected_payloads(logo)
        expected_order = _names_in_catalog_order(expected_names)

        result = backfill_company_logo_site_icons()

        logo.refresh_from_db()
        version.refresh_from_db()
        assert result == SiteIconBackfill(
            version=1,
            dry_run=False,
            changed=True,
            written=expected_order,
            would_write=(),
            reused=(),
        )
        assert _current_names(logo) == expected_order
        assert _version_names(logo.version) == expected_order
        assert logo.has_site_icons is True
        for variant in SITE_ICON_VARIANTS:
            digest = hashlib.sha256(expected_payloads[variant]).hexdigest()
            assert len(digest) == 64
            assert digest in expected_names[variant]
            assert default_storage.exists(expected_names[variant])
            assert stored_bytes(expected_names[variant]) == expected_payloads[variant]
        assert logo.version == 1
        assert logo.updated_at == updated_at
        assert version.created_at == created_at
        assert AuditLog.objects.count() == audit_rows

    def test_when_backfilled_should_store_a_valid_32_png_and_ico(self) -> None:
        logo = _legacy_logo(shape="circle")

        backfill_company_logo_site_icons()

        logo.refresh_from_db()
        site_icon = Image.open(BytesIO(stored_bytes(logo.site_icon_32.name)))
        ico = Image.open(BytesIO(stored_bytes(logo.site_icon_ico.name)))
        assert site_icon.format == "PNG"
        assert site_icon.size == (32, 32)
        assert ico.format == "ICO"
        assert ico.info["sizes"] == {(16, 16), (32, 32), (48, 48)}

    def test_when_run_again_should_be_a_no_op_with_the_same_names(self) -> None:
        logo = _legacy_logo()
        backfill_company_logo_site_icons()
        expected_names = _expected_names(logo)
        expected_order = _names_in_catalog_order(expected_names)

        result = backfill_company_logo_site_icons()

        logo.refresh_from_db()
        assert result.changed is False
        assert result.written == ()
        assert result.would_write == ()
        assert set(result.reused) == set(expected_order)
        assert _current_names(logo) == expected_order
        files = _token_files(logo)
        assert len(files) == 6
        for name in expected_order:
            assert name.rsplit("/", 1)[-1] in files


class TestSiteIconBackfillNoOpStates:
    """A complete identity, a complete run and a no-logo identity are no-ops."""

    def test_when_no_logo_should_do_nothing(self) -> None:
        result = backfill_company_logo_site_icons()

        assert result == SiteIconBackfill(
            version=None,
            dry_run=False,
            changed=False,
            written=(),
            would_write=(),
            reused=(),
        )
        assert CompanyLogoVersion.objects.count() == 0
        assert not CompanyLogo.objects.get(pk=COMPANY_LOGO_ID).has_logo

    def test_when_normal_save_already_has_site_icons_should_leave_them_alone(
        self,
    ) -> None:
        """Re-pointing a complete identity would orphan its existing files."""
        logo = stored_logo()
        existing_names = _current_names(logo)
        existing_files = _token_files(logo)

        result = backfill_company_logo_site_icons()

        logo.refresh_from_db()
        assert result.changed is False
        assert result.written == ()
        assert result.would_write == ()
        assert result.reused == existing_names
        assert _current_names(logo) == existing_names
        assert _token_files(logo) == existing_files
        assert len(existing_files) == 6

    def test_when_dry_run_should_report_without_writing(self) -> None:
        logo = _legacy_logo()
        expected_names = _expected_names(logo)
        expected_order = _names_in_catalog_order(expected_names)

        result = backfill_company_logo_site_icons(dry_run=True)

        logo.refresh_from_db()
        assert result == SiteIconBackfill(
            version=1,
            dry_run=True,
            changed=True,
            written=(),
            would_write=expected_order,
            reused=(),
        )
        assert _current_names(logo) == ("", "", "")
        assert _version_names(logo.version) == ("", "", "")
        for name in expected_order:
            assert not default_storage.exists(name)
        assert _token_files(logo) == ("display.png", "master.png", "small.png")

    def test_when_dry_run_after_a_complete_run_should_report_no_change(self) -> None:
        logo = _legacy_logo()
        backfill_company_logo_site_icons()
        expected_names = _expected_names(logo)

        result = backfill_company_logo_site_icons(dry_run=True)

        assert result.changed is False
        assert result.written == ()
        assert result.would_write == ()
        assert set(result.reused) == set(expected_names.values())


class TestSiteIconBackfillIntegrity:
    """Unsafe storage or database states abort without an overwrite."""

    @pytest.mark.parametrize("variant", SITE_ICON_VARIANTS)
    def test_when_deterministic_name_has_different_bytes_should_abort(
        self,
        variant: SiteIconVariant,
    ) -> None:
        logo = _legacy_logo()
        expected_names = _expected_names(logo)

        default_storage.save(expected_names[variant], ContentFile(b"foreign bytes"))

        with pytest.raises(CompanyLogoSiteIconBackfillError) as raised:
            backfill_company_logo_site_icons()

        assert str(raised.value) == SITE_ICON_BACKFILL_COLLISION_MESSAGE
        assert _current_names(logo) == ("", "", "")
        assert _version_names(logo.version) == ("", "", "")
        for other in SITE_ICON_VARIANTS:
            if other != variant:
                assert not default_storage.exists(expected_names[other])

    def test_when_current_version_row_is_missing_should_abort(self) -> None:
        logo = _legacy_logo()
        version = CompanyLogoVersion.objects.get(version=logo.version)
        version.delete()

        with pytest.raises(CompanyLogoSiteIconBackfillError) as raised:
            backfill_company_logo_site_icons()

        assert str(raised.value) == SITE_ICON_BACKFILL_VERSION_MISSING_MESSAGE
        assert _current_names(logo) == ("", "", "")
        subdirectories, files = default_storage.listdir(
            f"{LOGO_STORAGE_ROOT}/{version.token}"
        )
        assert subdirectories == []
        assert tuple(sorted(files)) == ("display.png", "master.png", "small.png")

    def test_when_singleton_is_missing_should_abort(self) -> None:
        CompanyLogo.objects.filter(pk=COMPANY_LOGO_ID).delete()

        with pytest.raises(CompanyLogoSiteIconBackfillError) as raised:
            backfill_company_logo_site_icons()

        assert str(raised.value) == SITE_ICON_BACKFILL_IDENTITY_MISSING_MESSAGE

    def test_when_storage_returns_an_alternative_name_should_abort(self) -> None:
        logo = _legacy_logo()
        saved_alternatives: list[str] = []
        original_save = default_storage.save

        def save_alternative(name: str, content: Any) -> str:
            real_name = original_save(f"{name}.alternative", content)
            saved_alternatives.append(real_name)
            return real_name

        with (
            patch(
                "apps.company.backfill.default_storage.save",
                side_effect=save_alternative,
            ),
            pytest.raises(CompanyLogoSiteIconBackfillError) as raised,
        ):
            backfill_company_logo_site_icons()

        assert str(raised.value) == SITE_ICON_BACKFILL_ALTERNATIVE_NAME_MESSAGE
        assert saved_alternatives
        for name in saved_alternatives:
            assert not default_storage.exists(name)
        assert _current_names(logo) == ("", "", "")
        assert _version_names(logo.version) == ("", "", "")
        assert _token_files(logo) == ("display.png", "master.png", "small.png")

    def test_when_a_deterministic_name_cannot_be_read_should_abort(self) -> None:
        logo = _legacy_logo()
        name = _expected_names(logo)["32"]
        default_storage.save(name, ContentFile(b"unreadable"))
        original_open = default_storage.open

        def open_with_site_icon_failure(
            storage_name: str,
            mode: str = "rb",
        ) -> Any:
            if storage_name == name:
                raise OSError("storage is unavailable")
            return original_open(storage_name, mode)

        with (
            patch(
                "apps.company.backfill.default_storage.open",
                side_effect=open_with_site_icon_failure,
            ),
            pytest.raises(CompanyLogoSiteIconBackfillError) as raised,
        ):
            backfill_company_logo_site_icons()

        assert str(raised.value) == SITE_ICON_BACKFILL_UNREADABLE_MESSAGE
        assert _current_names(logo) == ("", "", "")

    def test_when_the_master_cannot_be_read_should_use_operator_copy(self) -> None:
        logo = _legacy_logo()

        with (
            patch(
                "apps.company.backfill.read_company_logo_master",
                side_effect=CompanyLogoMasterUnavailableError(),
            ),
            pytest.raises(CompanyLogoSiteIconBackfillError) as raised,
        ):
            backfill_company_logo_site_icons()

        assert str(raised.value) == SITE_ICON_BACKFILL_MASTER_UNAVAILABLE_MESSAGE
        assert _current_names(logo) == ("", "", "")

    def test_when_writing_fails_should_use_operator_copy(self) -> None:
        logo = _legacy_logo()

        with (
            patch(
                "apps.company.backfill.default_storage.save",
                side_effect=OSError("storage is unavailable"),
            ),
            pytest.raises(CompanyLogoSiteIconBackfillError) as raised,
        ):
            backfill_company_logo_site_icons()

        assert str(raised.value) == SITE_ICON_BACKFILL_STORAGE_MESSAGE
        assert _current_names(logo) == ("", "", "")
        assert _token_files(logo) == ("display.png", "master.png", "small.png")

    def test_when_checking_existence_fails_should_use_operator_copy(self) -> None:
        logo = _legacy_logo()

        with (
            patch(
                "apps.company.backfill.default_storage.exists",
                side_effect=OSError("storage is unavailable"),
            ),
            pytest.raises(CompanyLogoSiteIconBackfillError) as raised,
        ):
            backfill_company_logo_site_icons()

        assert str(raised.value) == SITE_ICON_BACKFILL_STORAGE_MESSAGE
        assert _current_names(logo) == ("", "", "")
        assert _token_files(logo) == ("display.png", "master.png", "small.png")


class TestSiteIconBackfillFailureAndRetry:
    """A database failure cleans up this run and a retry reuses its names."""

    def test_when_database_fails_should_delete_only_the_files_written(
        self,
    ) -> None:
        logo = _legacy_logo()
        expected_names = _expected_names(logo)
        expected_order = _names_in_catalog_order(expected_names)

        with (
            patch(
                "apps.company.backfill._persist_names",
                side_effect=DatabaseError("database is unavailable"),
            ),
            pytest.raises(DatabaseError),
        ):
            backfill_company_logo_site_icons()

        assert _current_names(logo) == ("", "", "")
        assert _version_names(logo.version) == ("", "", "")
        for name in expected_order:
            assert not default_storage.exists(name)
        assert _token_files(logo) == ("display.png", "master.png", "small.png")

    def test_when_database_fails_should_keep_a_file_reused_by_the_run(
        self,
    ) -> None:
        logo = _legacy_logo()
        expected_names = _expected_names(logo)
        payloads = _expected_payloads(logo)
        reused_name = expected_names["32"]
        default_storage.save(reused_name, ContentFile(payloads["32"]))

        with (
            patch(
                "apps.company.backfill._persist_names",
                side_effect=DatabaseError("database is unavailable"),
            ),
            pytest.raises(DatabaseError),
        ):
            backfill_company_logo_site_icons()

        assert default_storage.exists(reused_name)
        for variant in ("ico", "apple"):
            assert not default_storage.exists(expected_names[variant])
        assert _current_names(logo) == ("", "", "")
        assert _version_names(logo.version) == ("", "", "")
        assert set(_token_files(logo)) == {
            "display.png",
            "master.png",
            "small.png",
            reused_name.rsplit("/", 1)[-1],
        }

    def test_when_retried_after_a_database_failure_should_reuse_the_names(
        self,
    ) -> None:
        logo = _legacy_logo()
        expected_names = _expected_names(logo)
        expected_order = _names_in_catalog_order(expected_names)
        with (
            patch(
                "apps.company.backfill._persist_names",
                side_effect=DatabaseError("database is unavailable"),
            ),
            pytest.raises(DatabaseError),
        ):
            backfill_company_logo_site_icons()

        result = backfill_company_logo_site_icons()

        logo.refresh_from_db()
        assert result.changed is True
        assert result.written == expected_order
        assert result.reused == ()
        assert _current_names(logo) == expected_order
        assert _version_names(logo.version) == expected_order
        for name in expected_order:
            assert default_storage.exists(name)

    def test_when_the_names_update_fails_should_roll_back_the_singleton(
        self,
    ) -> None:
        logo = _legacy_logo()

        def persist_then_fail(
            version: CompanyLogoVersion,
            names: Mapping[SiteIconVariant, str],
        ) -> None:
            del version
            CompanyLogo.objects.filter(pk=COMPANY_LOGO_ID).update(
                site_icon_32=names["32"],
                site_icon_ico=names["ico"],
                apple_touch_icon=names["apple"],
            )
            raise DatabaseError("database is unavailable")

        with (
            patch(
                "apps.company.backfill._persist_names",
                side_effect=persist_then_fail,
            ),
            pytest.raises(DatabaseError),
        ):
            backfill_company_logo_site_icons()

        assert _current_names(logo) == ("", "", "")
        assert _version_names(logo.version) == ("", "", "")
        assert _token_files(logo) == ("display.png", "master.png", "small.png")

    def test_when_cleanup_fails_should_leave_the_files_for_the_next_run(
        self,
    ) -> None:
        logo = _legacy_logo()
        expected_names = _expected_names(logo)
        expected_order = _names_in_catalog_order(expected_names)

        with (
            patch(
                "apps.company.backfill._persist_names",
                side_effect=DatabaseError("database is unavailable"),
            ),
            patch(
                "apps.company.backfill.default_storage.delete",
                side_effect=OSError("storage is unavailable"),
            ),
            pytest.raises(DatabaseError),
        ):
            backfill_company_logo_site_icons()

        for name in expected_order:
            assert default_storage.exists(name)
        files = _token_files(logo)
        assert len(files) == 6
        for name in expected_order:
            assert name.rsplit("/", 1)[-1] in files

        result = backfill_company_logo_site_icons()

        logo.refresh_from_db()
        assert result.changed is True
        assert result.written == ()
        assert set(result.reused) == set(expected_order)
        assert _current_names(logo) == expected_order
        assert len(_token_files(logo)) == 6


class TestSiteIconBackfillRoutes:
    """The stable and versioned routes reflect the repaired identity."""

    def test_before_and_after_should_switch_from_monogram_to_logo(self) -> None:
        logo = _legacy_logo()
        stable_url = reverse("company:site_icon_current", args=["32"])
        versioned_url = reverse("company:site_icon", args=[logo.version, "32"])

        before = Client().get(stable_url)
        before_versioned = Client().get(versioned_url)

        backfill_company_logo_site_icons()

        after = Client().get(stable_url)
        after_versioned = Client().get(versioned_url)
        logo.refresh_from_db()
        assert before.status_code == 200
        assert before["ETag"].startswith('"monogram-')
        assert before_versioned.status_code == 404
        assert before_versioned["Cache-Control"] == "no-store"
        assert after.status_code == 200
        assert after["ETag"].startswith('"logo-')
        assert after.content == stored_bytes(logo.site_icon_32.name)
        assert after_versioned.status_code == 200
        assert after_versioned.content == stored_bytes(logo.site_icon_32.name)


class TestBackfillCommand:
    """The management command reports the same state the service returned."""

    def test_when_run_should_report_the_completed_version(self) -> None:
        _legacy_logo()
        output = StringIO()

        call_command("backfill_company_logo_site_icons", stdout=output)

        assert "Site icons completados para la versión 1." in output.getvalue()
        assert "Archivos escritos: 3" in output.getvalue()

    def test_when_run_again_should_report_no_changes(self) -> None:
        _legacy_logo()
        call_command("backfill_company_logo_site_icons", stdout=StringIO())
        output = StringIO()

        call_command("backfill_company_logo_site_icons", stdout=output)

        assert (
            "Los Site icons de la versión 1 ya estaban completos; no hubo cambios."
            in output.getvalue()
        )

    def test_when_dry_run_should_not_write(self) -> None:
        _legacy_logo()
        output = StringIO()

        call_command(
            "backfill_company_logo_site_icons",
            "--dry-run",
            stdout=output,
        )

        assert "Simulación: no se escribió ningún archivo." in output.getvalue()
        assert "se escribirían 3 archivos y se reutilizarían 0." in output.getvalue()
        assert CompanyLogoVersion.objects.get(version=1).site_icon_32_name == ""

    def test_when_no_logo_should_report_nothing_to_do(self) -> None:
        output = StringIO()

        call_command("backfill_company_logo_site_icons", stdout=output)

        assert (
            "La empresa no tiene logo: no hay Site icons que completar."
            in output.getvalue()
        )

    def test_when_a_deterministic_name_collides_should_raise_command_error(
        self,
    ) -> None:
        logo = _legacy_logo()
        collision = _expected_names(logo)["32"]
        default_storage.save(collision, ContentFile(b"foreign bytes"))

        with pytest.raises(CommandError) as raised:
            call_command("backfill_company_logo_site_icons")

        assert str(raised.value) == SITE_ICON_BACKFILL_COLLISION_MESSAGE
