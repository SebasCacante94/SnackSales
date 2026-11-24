"""Service and image-processing seams of the company logo (ADR 0019).

These tests exercise the external contract: the persisted singleton, the
version row, the real storage names, the served PNG payloads, the audit rows
and the failure outcomes. They never assert a private helper call order.
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from threading import Barrier, Thread
from typing import Any, cast
from unittest.mock import patch

import pytest
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connections
from PIL import Image

from apps.accounts.models import User
from apps.accounts.permissions import sync_permission_catalog
from apps.audit.models import AuditLog
from apps.company.exceptions import (
    CompanyLogoMasterUnavailableError,
    CompanyLogoNotSetError,
    CompanyLogoPermissionDeniedError,
    CompanyLogoStorageError,
    CompanyLogoVersionConflictError,
    InvalidCompanyLogoError,
    InvalidCompanyLogoShapeError,
)
from apps.company.models import (
    COMPANY_LOGO_ID,
    CompanyLogo,
    CompanyLogoVersion,
)
from apps.company.services import (
    change_company_logo_shape,
    remove_company_logo,
    set_company_logo,
)
from apps.company.shapes import LogoShape
from apps.company.tests.images import (
    alpha_at,
    animated_webp_upload,
    logo_upload,
    stored_bytes,
    stored_image,
    transparent_logo_upload,
)
from apps.company.tests.support import administrator, stored_logo, vendor

pytestmark = pytest.mark.django_db


def _logo() -> CompanyLogo:
    """Return the current singleton row."""
    return CompanyLogo.objects.get(pk=COMPANY_LOGO_ID)


def _files_under(root: Path) -> list[Path]:
    """Return every stored file below ``root``, for orphan assertions."""
    return sorted(path for path in root.rglob("*") if path.is_file())


def _bmp_upload() -> SimpleUploadedFile:
    """Return a decodable image whose format is outside the contract."""
    buffer = BytesIO()
    Image.new("RGB", (1024, 1024), color="red").save(buffer, format="BMP")
    return SimpleUploadedFile(
        "imagen.bmp",
        buffer.getvalue(),
        content_type="image/bmp",
    )


class TestSetCompanyLogo:
    """The successful write path and its audit trail."""

    def test_when_valid_circle_png_should_store_six_files(
        self, media_root: Path
    ) -> None:
        admin = administrator()

        logo = set_company_logo(
            actor=admin,
            image=logo_upload(size=1024),
            shape="circle",
        )
        logo.refresh_from_db()

        assert logo.version == 1
        assert logo.shape == "circle"
        assert logo.has_logo is True
        assert logo.has_site_icons is True
        assert logo.updated_at is not None
        assert CompanyLogo.objects.count() == 1

        version = CompanyLogoVersion.objects.get(version=1)
        names = (
            version.master_name,
            version.display_name,
            version.small_name,
            version.site_icon_32_name,
            version.site_icon_ico_name,
            version.apple_touch_icon_name,
        )
        assert names == (
            logo.master.name,
            logo.display.name,
            logo.small.name,
            logo.site_icon_32.name,
            logo.site_icon_ico.name,
            logo.apple_touch_icon.name,
        )
        assert len(names) == len(set(names)) == 6
        for name in names:
            assert default_storage.exists(name)
            assert (media_root / name).is_file()
        assert len(_files_under(media_root)) == 6

        master = stored_image(logo.master.name)
        display = stored_image(logo.display.name)
        small = stored_image(logo.small.name)
        assert master.size == (1024, 1024)
        assert display.size == (512, 512)
        assert small.size == (128, 128)
        for image in (master, display, small):
            assert image.mode == "RGBA"
        # The circle leaves the corners transparent and the centre opaque.
        assert alpha_at(display, (0, 0)) == 0
        assert alpha_at(display, (256, 256)) == 255
        assert alpha_at(master, (0, 0)) == 255

        site_icon_32 = stored_image(logo.site_icon_32.name)
        apple_touch = stored_image(logo.apple_touch_icon.name)
        assert site_icon_32.size == (32, 32)
        assert site_icon_32.mode == "RGBA"
        assert alpha_at(site_icon_32, (0, 0)) == 0
        assert alpha_at(site_icon_32, (16, 16)) == 255
        assert apple_touch.size == (180, 180)
        assert apple_touch.mode == "RGB"
        assert apple_touch.getpixel((0, 0)) == (255, 255, 255)

    def test_when_first_logo_keeps_circle_should_audit_only_logo(self) -> None:
        set_company_logo(actor=administrator(), image=logo_upload(size=1024))

        rows = list(
            AuditLog.objects.filter(
                action=AuditLog.Action.COMPANY_LOGO_UPDATED
            ).order_by("created_at")
        )
        assert len(rows) == 1
        row = rows[0]
        assert row.entity_type == "company.companylogo"
        assert row.entity_id == COMPANY_LOGO_ID
        assert row.field == "logo"
        assert row.old_value == ""
        assert row.new_value == "v1"
        assert row.user is not None

    def test_when_first_logo_changes_shape_should_audit_both_fields(self) -> None:
        set_company_logo(
            actor=administrator(), image=logo_upload(size=1024), shape="square"
        )

        rows = {
            row.field: row
            for row in AuditLog.objects.filter(
                action=AuditLog.Action.COMPANY_LOGO_UPDATED
            )
        }
        assert set(rows) == {"logo", "shape"}
        assert rows["shape"].old_value == "Circular"
        assert rows["shape"].new_value == "Cuadrada"
        # No image bytes or storage paths ever reach the audit trail.
        assert "company/logo/" not in (rows["logo"].new_value or "")

    def test_when_shape_is_omitted_should_preserve_the_stored_shape(self) -> None:
        """A direct image post without a shape never re-masks the logo."""
        set_company_logo(
            actor=administrator(),
            image=logo_upload(size=1024),
            shape="rounded",
        )
        shape_rows = _shape_rows()

        logo = set_company_logo(actor=administrator(), image=logo_upload(size=512))

        assert logo.version == 2
        assert logo.shape == "rounded"
        assert len(_shape_rows()) == len(shape_rows) == 1

    def test_when_replacing_should_keep_previous_version_and_audit_v1_to_v2(
        self,
    ) -> None:
        admin = administrator()
        first = set_company_logo(actor=admin, image=logo_upload(size=1024))
        first_master = first.master.name
        second = set_company_logo(actor=admin, image=logo_upload(size=512))
        second.refresh_from_db()

        assert second.version == 2
        assert CompanyLogoVersion.objects.count() == 2
        assert default_storage.exists(first_master)
        assert CompanyLogoVersion.objects.filter(version=1).exists()

        logos = AuditLog.objects.filter(
            action=AuditLog.Action.COMPANY_LOGO_UPDATED,
            field="logo",
        ).order_by("created_at")
        assert [(row.old_value, row.new_value) for row in logos] == [
            ("", "v1"),
            ("v1", "v2"),
        ]

    @pytest.mark.parametrize("format_", ["PNG", "JPEG", "WEBP"])
    def test_when_supported_raster_format_should_accept(self, format_: str) -> None:
        logo = set_company_logo(
            actor=administrator(),
            image=logo_upload(size=1024, format_=format_),
        )

        assert logo.has_logo
        assert stored_image(logo.master.name).format == "PNG"

    @pytest.mark.parametrize("side", [512, 1024])
    def test_when_side_is_at_the_boundary_should_accept(self, side: int) -> None:
        logo = set_company_logo(actor=administrator(), image=logo_upload(size=side))

        assert stored_image(logo.master.name).size == (1024, 1024)

    @pytest.mark.parametrize("shape", ["square", "rounded", "circle"])
    def test_when_shape_applied_should_mask_display_corners(self, shape: str) -> None:
        logo = set_company_logo(
            actor=administrator(),
            image=logo_upload(size=1024),
            shape=shape,
        )
        display = stored_image(logo.display.name)

        corner_alpha = alpha_at(display, (0, 0))
        assert alpha_at(display, (256, 256)) == 255
        if shape == "square":
            assert corner_alpha == 255
        else:
            assert corner_alpha == 0

    def test_when_jpeg_has_exif_should_store_a_stripped_png(
        self, media_root: Path
    ) -> None:
        source = Image.new("RGB", (1024, 1024), color=(20, 40, 60))
        exif = Image.Exif()
        exif[274] = 6  # Orientation: rotate 90 degrees clockwise
        buffer = BytesIO()
        source.save(buffer, format="JPEG", exif=exif)
        upload = SimpleUploadedFile(
            "oriented.jpg",
            buffer.getvalue(),
            content_type="image/jpeg",
        )

        logo = set_company_logo(actor=administrator(), image=upload)

        stored = stored_image(logo.master.name)
        assert stored.format == "PNG"
        assert dict(stored.getexif()) == {}
        assert len(_files_under(media_root)) == 6


class TestSetCompanyLogoPermission:
    """The service, not only the future screen, enforces the codename."""

    def test_when_actor_is_none_should_deny_and_write_nothing(
        self, media_root: Path
    ) -> None:
        with pytest.raises(CompanyLogoPermissionDeniedError):
            set_company_logo(actor=None, image=logo_upload())

        assert _logo().version == 0
        assert CompanyLogoVersion.objects.count() == 0
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.COMPANY_LOGO_UPDATED
        ).exists()
        assert _files_under(media_root) == []

    def test_when_actor_is_a_vendor_should_deny(self, media_root: Path) -> None:
        vendor_actor = vendor()

        with pytest.raises(CompanyLogoPermissionDeniedError):
            set_company_logo(actor=vendor_actor, image=logo_upload())

        assert CompanyLogoVersion.objects.count() == 0
        assert _files_under(media_root) == []

    def test_when_shape_is_unknown_should_reject_before_processing(
        self, media_root: Path
    ) -> None:
        with pytest.raises(InvalidCompanyLogoShapeError):
            set_company_logo(
                actor=administrator(),
                image=logo_upload(),
                shape=cast(LogoShape, "hexagon"),
            )

        assert _logo().version == 0
        assert _files_under(media_root) == []


class TestSetCompanyLogoValidation:
    """The image contract rejects every invalid shape before any write."""

    @pytest.mark.parametrize(
        "upload",
        [
            SimpleUploadedFile("fake.png", b"not an image", content_type="image/png"),
            SimpleUploadedFile(
                "big.png",
                b"x" * (5 * 1024 * 1024 + 1),
                content_type="image/png",
            ),
            _bmp_upload(),
        ],
    )
    def test_when_file_is_not_an_accepted_image_should_reject_without_writing(
        self,
        upload: SimpleUploadedFile,
        media_root: Path,
    ) -> None:
        with pytest.raises(InvalidCompanyLogoError):
            set_company_logo(actor=administrator(), image=upload)

        assert _logo().version == 0
        assert CompanyLogoVersion.objects.count() == 0
        assert _files_under(media_root) == []

    @pytest.mark.parametrize(
        "size",
        [511, 1025, (1024, 512)],
    )
    def test_when_dimensions_are_outside_the_contract_should_reject(
        self,
        size: int | tuple[int, int],
        media_root: Path,
    ) -> None:
        with pytest.raises(InvalidCompanyLogoError):
            set_company_logo(actor=administrator(), image=logo_upload(size=size))

        assert _logo().version == 0
        assert CompanyLogoVersion.objects.count() == 0
        assert _files_under(media_root) == []

    def test_when_image_is_animated_should_reject(self, media_root: Path) -> None:
        with pytest.raises(InvalidCompanyLogoError):
            set_company_logo(actor=administrator(), image=animated_webp_upload())

        assert _logo().version == 0
        assert _files_under(media_root) == []

    def test_when_image_is_fully_transparent_should_reject(
        self, media_root: Path
    ) -> None:
        with pytest.raises(InvalidCompanyLogoError):
            set_company_logo(actor=administrator(), image=transparent_logo_upload())

        assert _logo().version == 0
        assert _files_under(media_root) == []


class TestSetCompanyLogoFailures:
    """Storage and database failures leave the live identity untouched."""

    def test_when_a_variant_write_fails_should_clean_and_keep_previous(
        self, failing_storage: Path
    ) -> None:
        with pytest.raises(CompanyLogoStorageError):
            set_company_logo(actor=administrator(), image=logo_upload())

        assert _logo().version == 0
        assert _logo().has_logo is False
        assert _logo().has_site_icons is False
        assert CompanyLogoVersion.objects.count() == 0
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.COMPANY_LOGO_UPDATED
        ).exists()
        assert _files_under(failing_storage) == []

    def test_when_a_site_icon_write_fails_should_clean_every_written_file(
        self, failing_site_icon_storage: Path
    ) -> None:
        """A failure on the sixth file still removes the five before it."""
        with pytest.raises(CompanyLogoStorageError):
            set_company_logo(actor=administrator(), image=logo_upload())

        assert _logo().version == 0
        assert _logo().has_logo is False
        assert _logo().has_site_icons is False
        assert CompanyLogoVersion.objects.count() == 0
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.COMPANY_LOGO_UPDATED
        ).exists()
        assert _files_under(failing_site_icon_storage) == []

    def test_when_site_icon_write_fails_on_replacement_should_keep_previous(
        self, media_root: Path
    ) -> None:
        admin = administrator()
        logo = stored_logo(shape="circle")
        names = (
            logo.master.name,
            logo.display.name,
            logo.small.name,
            logo.site_icon_32.name,
            logo.site_icon_ico.name,
            logo.apple_touch_icon.name,
        )
        files_before = _files_under(media_root)
        real_save = default_storage.save

        def fail_apple(name: str, content: Any, max_length: int | None = None) -> str:
            if name.endswith("/apple_touch_icon.png"):
                raise OSError("the storage backend is unavailable")
            return real_save(name, content, max_length)

        with (
            patch.object(default_storage, "save", side_effect=fail_apple),
            pytest.raises(CompanyLogoStorageError),
        ):
            set_company_logo(actor=admin, image=logo_upload(size=512))

        refreshed = _logo()
        assert refreshed.version == 1
        assert refreshed.shape == "circle"
        assert (
            refreshed.master.name,
            refreshed.display.name,
            refreshed.small.name,
            refreshed.site_icon_32.name,
            refreshed.site_icon_ico.name,
            refreshed.apple_touch_icon.name,
        ) == names
        assert CompanyLogoVersion.objects.count() == 1
        assert _files_under(media_root) == files_before
        assert _shape_rows() == []

    def test_when_database_fails_after_writing_should_leave_orphans_and_retry(
        self, media_root: Path
    ) -> None:
        admin = administrator()
        first = set_company_logo(actor=admin, image=logo_upload(size=1024))
        first_names = (
            first.master.name,
            first.display.name,
            first.small.name,
            first.site_icon_32.name,
            first.site_icon_ico.name,
            first.apple_touch_icon.name,
        )

        with (
            patch(
                "apps.company.services.log_action",
                side_effect=RuntimeError("database is unavailable"),
            ),
            pytest.raises(RuntimeError),
        ):
            set_company_logo(actor=admin, image=logo_upload(size=512))

        current = _logo()
        assert current.version == 1
        assert (
            current.master.name,
            current.display.name,
            current.small.name,
            current.site_icon_32.name,
            current.site_icon_ico.name,
            current.apple_touch_icon.name,
        ) == first_names
        assert CompanyLogoVersion.objects.count() == 1
        assert (
            AuditLog.objects.filter(action=AuditLog.Action.COMPANY_LOGO_UPDATED).count()
            == 1
        )
        # The rolled-back attempt left its six files under a token no version
        # row references; the previous version still serves its own files.
        assert len(_files_under(media_root)) == 12

        recovered = set_company_logo(actor=admin, image=logo_upload(size=512))
        recovered.refresh_from_db()

        assert recovered.version == 2
        assert CompanyLogoVersion.objects.count() == 2
        assert CompanyLogoVersion.objects.filter(version=2).exists()
        assert len(_files_under(media_root)) == 18
        assert (
            AuditLog.objects.filter(
                action=AuditLog.Action.COMPANY_LOGO_UPDATED,
                field="logo",
            ).count()
            == 2
        )

    def test_when_backend_returns_a_suffixed_name_should_store_the_real_name(
        self, suffixed_storage: Path
    ) -> None:
        logo = set_company_logo(actor=administrator(), image=logo_upload())
        version = CompanyLogoVersion.objects.get(version=1)
        master_name = logo.master.name
        display_name = logo.display.name
        small_name = logo.small.name
        site_icon_32_name = logo.site_icon_32.name
        site_icon_ico_name = logo.site_icon_ico.name
        apple_touch_icon_name = logo.apple_touch_icon.name
        assert master_name is not None
        assert display_name is not None
        assert small_name is not None
        assert site_icon_32_name is not None
        assert site_icon_ico_name is not None
        assert apple_touch_icon_name is not None

        assert master_name.endswith("/master_real.png")
        assert display_name.endswith("/display_real.png")
        assert small_name.endswith("/small_real.png")
        assert site_icon_32_name.endswith("/site_icon_32_real.png")
        assert site_icon_ico_name.endswith("/site_icon_real.ico")
        assert apple_touch_icon_name.endswith("/apple_touch_icon_real.png")
        assert version.master_name == master_name
        assert version.site_icon_32_name == site_icon_32_name
        assert version.site_icon_ico_name == site_icon_ico_name
        assert version.apple_touch_icon_name == apple_touch_icon_name
        assert default_storage.exists(master_name)
        assert stored_image(master_name).size == (1024, 1024)
        assert stored_image(site_icon_32_name).size == (32, 32)
        assert Image.open(BytesIO(stored_bytes(site_icon_ico_name))).format == "ICO"
        assert stored_image(apple_touch_icon_name).size == (180, 180)


def _shape_rows() -> list[AuditLog]:
    """Return the shape audit rows in creation order."""
    return list(
        AuditLog.objects.filter(
            action=AuditLog.Action.COMPANY_LOGO_UPDATED,
            field="shape",
        ).order_by("created_at", "id")
    )


class TestChangeCompanyLogoShape:
    """A shape-only change regenerates from the master without a new upload."""

    def test_when_shape_changes_should_regenerate_and_create_a_version(
        self, media_root: Path
    ) -> None:
        admin = administrator()
        first = stored_logo(shape="circle")
        first_version = CompanyLogoVersion.objects.get(version=1)
        first_names = (
            first.master.name,
            first.display.name,
            first.small.name,
        )

        result = change_company_logo_shape(
            actor=admin,
            shape="square",
            expected_version=1,
        )
        changed = result.logo
        changed.refresh_from_db()

        assert result.changed is True
        assert changed.version == 2
        assert changed.shape == "square"
        assert CompanyLogoVersion.objects.count() == 2
        second_version = CompanyLogoVersion.objects.get(version=2)
        assert second_version.token != first_version.token
        assert second_version.master_name == changed.master.name
        assert changed.master.name != first_names[0]
        assert changed.display.name != first_names[1]
        assert changed.small.name != first_names[2]
        assert (
            changed.master.name,
            changed.display.name,
            changed.small.name,
            changed.site_icon_32.name,
            changed.site_icon_ico.name,
            changed.apple_touch_icon.name,
        ) == (
            second_version.master_name,
            second_version.display_name,
            second_version.small_name,
            second_version.site_icon_32_name,
            second_version.site_icon_ico_name,
            second_version.apple_touch_icon_name,
        )
        assert stored_image(changed.master.name).size == (1024, 1024)
        assert stored_image(changed.display.name).size == (512, 512)
        assert stored_image(changed.small.name).size == (128, 128)
        # The square mask leaves the corner opaque; the circle version did not.
        assert alpha_at(stored_image(changed.display.name), (0, 0)) == 255
        assert alpha_at(stored_image(first.display.name), (0, 0)) == 0
        # The Site icons follow the new shape too.
        assert alpha_at(stored_image(changed.site_icon_32.name), (0, 0)) == 255
        assert alpha_at(stored_image(first.site_icon_32.name), (0, 0)) == 0
        # The previous version and its six files are retained.
        assert CompanyLogoVersion.objects.filter(version=1).exists()
        for name in first_names:
            assert default_storage.exists(name)
        assert len(_files_under(media_root)) == 12

    def test_when_only_shape_changes_should_audit_only_the_shape(self) -> None:
        admin = administrator()
        stored_logo(shape="circle")

        change_company_logo_shape(
            actor=admin,
            shape="rounded",
            expected_version=1,
        )

        rows = _shape_rows()
        assert len(rows) == 1
        assert rows[0].old_value == "Circular"
        assert rows[0].new_value == "Redondeada"
        assert rows[0].user is not None
        # The image itself did not change, so no second logo row is written.
        logo_rows = AuditLog.objects.filter(
            action=AuditLog.Action.COMPANY_LOGO_UPDATED,
            field="logo",
        )
        assert logo_rows.count() == 1
        assert logo_rows.get().new_value == "v1"

    def test_when_shape_is_the_stored_one_should_not_bump_or_audit(self) -> None:
        admin = administrator()
        stored_logo(shape="circle")

        result = change_company_logo_shape(
            actor=admin,
            shape="circle",
            expected_version=1,
        )

        assert result.changed is False
        assert result.logo.version == 1
        assert CompanyLogoVersion.objects.count() == 1
        assert _shape_rows() == []

    def test_when_expected_version_is_stale_should_reject_and_keep_current(
        self, media_root: Path
    ) -> None:
        admin = administrator()
        stored_logo(shape="circle")
        result = change_company_logo_shape(
            actor=admin,
            shape="square",
            expected_version=1,
        )
        current = result.logo
        current.refresh_from_db()
        assert result.changed is True
        current_names = (current.master.name, current.display.name, current.small.name)
        files_before = _files_under(media_root)
        audit_before = _shape_rows()

        with pytest.raises(CompanyLogoVersionConflictError):
            change_company_logo_shape(
                actor=admin,
                shape="rounded",
                expected_version=1,
            )

        refreshed = _logo()
        assert refreshed.version == 2
        assert refreshed.shape == "square"
        assert (
            refreshed.master.name,
            refreshed.display.name,
            refreshed.small.name,
        ) == current_names
        assert CompanyLogoVersion.objects.count() == 2
        assert _files_under(media_root) == files_before
        assert _shape_rows() == audit_before

    def test_when_there_is_no_logo_should_reject_without_writing(
        self, media_root: Path
    ) -> None:
        with pytest.raises(CompanyLogoNotSetError):
            change_company_logo_shape(
                actor=administrator(),
                shape="square",
                expected_version=0,
            )

        assert _logo().version == 0
        assert CompanyLogoVersion.objects.count() == 0
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.COMPANY_LOGO_UPDATED
        ).exists()
        assert _files_under(media_root) == []

    def test_when_master_file_is_gone_should_reject_and_keep_current(
        self, media_root: Path
    ) -> None:
        admin = administrator()
        logo = stored_logo(shape="circle")
        names = (logo.master.name, logo.display.name, logo.small.name)
        default_storage.delete(logo.master.name)
        files_before = _files_under(media_root)

        with pytest.raises(CompanyLogoMasterUnavailableError):
            change_company_logo_shape(
                actor=admin,
                shape="square",
                expected_version=1,
            )

        refreshed = _logo()
        assert refreshed.version == 1
        assert refreshed.shape == "circle"
        assert (
            refreshed.master.name,
            refreshed.display.name,
            refreshed.small.name,
        ) == names
        assert CompanyLogoVersion.objects.count() == 1
        assert _files_under(media_root) == files_before
        assert _shape_rows() == []

    def test_when_master_is_corrupt_should_reject_and_keep_current(self) -> None:
        admin = administrator()
        logo = stored_logo(shape="circle")
        default_storage.delete(logo.master.name)
        corrupt_name = default_storage.save(
            logo.master.name,
            ContentFile(b"not an image"),
        )

        with pytest.raises(CompanyLogoMasterUnavailableError):
            change_company_logo_shape(
                actor=admin,
                shape="square",
                expected_version=1,
            )

        refreshed = _logo()
        assert refreshed.version == 1
        assert refreshed.shape == "circle"
        assert refreshed.master.name == corrupt_name
        assert CompanyLogoVersion.objects.count() == 1
        assert _shape_rows() == []

    def test_when_shape_change_storage_fails_should_keep_previous(
        self, media_root: Path
    ) -> None:
        admin = administrator()
        logo = stored_logo(shape="circle")
        names = (logo.master.name, logo.display.name, logo.small.name)
        files_before = _files_under(media_root)

        with (
            patch(
                "apps.company.services.default_storage.save",
                side_effect=OSError("storage is unavailable"),
            ),
            pytest.raises(CompanyLogoStorageError),
        ):
            change_company_logo_shape(
                actor=admin,
                shape="square",
                expected_version=1,
            )

        refreshed = _logo()
        assert refreshed.version == 1
        assert refreshed.shape == "circle"
        assert (
            refreshed.master.name,
            refreshed.display.name,
            refreshed.small.name,
        ) == names
        assert CompanyLogoVersion.objects.count() == 1
        assert _files_under(media_root) == files_before
        assert _shape_rows() == []

    def test_when_actor_cannot_manage_should_deny(self) -> None:
        stored_logo()

        with pytest.raises(CompanyLogoPermissionDeniedError):
            change_company_logo_shape(
                actor=None,
                shape="square",
                expected_version=1,
            )
        with pytest.raises(CompanyLogoPermissionDeniedError):
            change_company_logo_shape(
                actor=vendor(),
                shape="square",
                expected_version=1,
            )

        assert _logo().version == 1
        assert _shape_rows() == []

    def test_when_shape_is_unknown_should_reject_before_locking(self) -> None:
        stored_logo()

        with pytest.raises(InvalidCompanyLogoShapeError):
            change_company_logo_shape(
                actor=administrator(),
                shape=cast(LogoShape, "hexagon"),
                expected_version=1,
            )

        assert _logo().version == 1


class TestChangeCompanyLogoShapeConcurrency:
    """The version check happens after the row lock, against committed state."""

    @pytest.mark.django_db(transaction=True)
    def test_when_two_shape_changes_race_should_apply_exactly_one(self) -> None:
        """A transaction test starts from a flushed DB, so reseed the catalog.

        The two connections exercise the singleton lock: one change commits,
        and the other compares ``expected_version`` against the committed row
        after acquiring the lock, so exactly one wins and one conflicts.
        """
        sync_permission_catalog()
        # Transaction tests run against a flushed database. The permission
        # catalog and the CompanyLogo singleton are data-migration rows, so
        # both must exist again before the service can lock the singleton.
        CompanyLogo.objects.get_or_create(pk=COMPANY_LOGO_ID)
        admin = administrator()
        stored_logo(shape="circle")
        actor_id = admin.pk
        barrier = Barrier(2)
        outcomes: dict[str, str] = {}
        errors: list[BaseException] = []

        def worker(label: str, shape: LogoShape) -> None:
            connections.close_all()
            try:
                actor = User.objects.get(pk=actor_id)
                barrier.wait()
                try:
                    result = change_company_logo_shape(
                        actor=actor,
                        shape=shape,
                        expected_version=1,
                    )
                    outcomes[label] = "changed" if result.changed else "unchanged"
                except CompanyLogoVersionConflictError:
                    outcomes[label] = "conflict"
            except BaseException as exc:  # pragma: no cover - unexpected
                errors.append(exc)
            finally:
                connections.close_all()

        threads = [
            Thread(target=worker, args=("square", "square")),
            Thread(target=worker, args=("rounded", "rounded")),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

        assert not errors
        assert not any(thread.is_alive() for thread in threads)
        assert sorted(outcomes.values()) == ["changed", "conflict"]
        current = _logo()
        assert current.version == 2
        assert current.shape in {"square", "rounded"}
        assert CompanyLogoVersion.objects.count() == 2
        assert len(_shape_rows()) == 1


class TestRemoveCompanyLogo:
    """Removal returns to the initial fallback and retains every version."""

    def test_when_logo_is_removed_should_clear_fields_and_audit_both(
        self, media_root: Path
    ) -> None:
        admin = administrator()
        logo = stored_logo(shape="rounded")
        names = (
            logo.master.name,
            logo.display.name,
            logo.small.name,
            logo.site_icon_32.name,
            logo.site_icon_ico.name,
            logo.apple_touch_icon.name,
        )

        result = remove_company_logo(actor=admin)
        removed = result.logo
        removed.refresh_from_db()

        assert result.changed is True
        assert removed.version == 2
        assert removed.has_logo is False
        assert removed.has_site_icons is False
        assert removed.shape == "circle"
        assert removed.updated_at is None
        assert (
            removed.master.name,
            removed.display.name,
            removed.small.name,
            removed.site_icon_32.name,
            removed.site_icon_ico.name,
            removed.apple_touch_icon.name,
        ) == ("", "", "", "", "", "")
        assert CompanyLogoVersion.objects.filter(version=1).exists()
        for name in names:
            assert default_storage.exists(name)
        assert len(_files_under(media_root)) == 6

        audit = AuditLog.objects.filter(action=AuditLog.Action.COMPANY_LOGO_UPDATED)
        logo_row = audit.get(field="logo", old_value="v1")
        assert logo_row.new_value == ""
        shape_row = audit.get(
            field="shape",
            old_value="Redondeada",
            new_value="Circular",
        )
        assert shape_row.user is not None

    def test_when_logo_was_already_circular_should_audit_only_the_logo(
        self,
    ) -> None:
        logo = stored_logo(shape="circle")
        assert logo.version == 1

        remove_company_logo(actor=administrator())

        rows = list(
            AuditLog.objects.filter(
                action=AuditLog.Action.COMPANY_LOGO_UPDATED,
                field="logo",
            )
        )
        assert {(row.old_value, row.new_value) for row in rows} == {
            ("", "v1"),
            ("v1", ""),
        }
        assert _shape_rows() == []
        assert _logo().version == 2

    def test_when_there_is_no_logo_and_circle_should_not_write(self) -> None:
        result = remove_company_logo(actor=administrator())

        assert result.changed is False
        assert result.logo.version == 0
        assert CompanyLogoVersion.objects.count() == 0
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.COMPANY_LOGO_UPDATED
        ).exists()

    def test_when_actor_cannot_manage_should_deny_and_keep_the_logo(self) -> None:
        logo = stored_logo(shape="rounded")

        with pytest.raises(CompanyLogoPermissionDeniedError):
            remove_company_logo(actor=None)
        with pytest.raises(CompanyLogoPermissionDeniedError):
            remove_company_logo(actor=vendor())

        refreshed = _logo()
        assert refreshed.version == logo.version
        assert refreshed.has_logo is True
        assert refreshed.shape == "rounded"
