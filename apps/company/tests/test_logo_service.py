"""Service and image-processing seams of the company logo (ADR 0019).

These tests exercise the external contract: the persisted singleton, the
version row, the real storage names, the served PNG payloads, the audit rows
and the failure outcomes. They never assert a private helper call order.
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import cast
from unittest.mock import patch

import pytest
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from apps.accounts.models import User
from apps.accounts.tests.factories import AdministratorFactory, VendorFactory
from apps.audit.models import AuditLog
from apps.company.exceptions import (
    CompanyLogoPermissionDeniedError,
    CompanyLogoStorageError,
    InvalidCompanyLogoError,
    InvalidCompanyLogoShapeError,
)
from apps.company.models import (
    COMPANY_LOGO_ID,
    CompanyLogo,
    CompanyLogoVersion,
)
from apps.company.services import set_company_logo
from apps.company.shapes import LogoShape
from apps.company.tests.images import (
    animated_webp_upload,
    logo_upload,
    transparent_logo_upload,
)

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _isolated_media(media_root: Path) -> None:
    """Keep every write in this module inside a temporary media root."""
    del media_root


def _admin() -> User:
    """Return a business Administrator holding ``company.manage_logo``."""
    return cast(User, AdministratorFactory())


def _stored_image(name: str) -> Image.Image:
    """Open one stored variant and return its loaded pixels."""
    with default_storage.open(name, "rb") as stored:
        image = Image.open(BytesIO(stored.read()))
        image.load()
        return image


def _alpha(image: Image.Image, position: tuple[int, int]) -> int:
    """Return the alpha byte at ``position`` of an RGBA image."""
    pixel = image.getpixel(position)
    assert isinstance(pixel, tuple)
    return int(pixel[-1])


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

    def test_when_valid_circle_png_should_store_three_variants(
        self, media_root: Path
    ) -> None:
        admin = _admin()

        logo = set_company_logo(
            actor=admin,
            image=logo_upload(size=1024),
            shape="circle",
        )
        logo.refresh_from_db()

        assert logo.version == 1
        assert logo.shape == "circle"
        assert logo.has_logo is True
        assert logo.updated_at is not None
        assert CompanyLogo.objects.count() == 1

        version = CompanyLogoVersion.objects.get(version=1)
        assert version.master_name == logo.master.name
        assert version.display_name == logo.display.name
        assert version.small_name == logo.small.name
        for name in (version.master_name, version.display_name, version.small_name):
            assert default_storage.exists(name)
            assert (media_root / name).is_file()

        master = _stored_image(logo.master.name)
        display = _stored_image(logo.display.name)
        small = _stored_image(logo.small.name)
        assert master.size == (1024, 1024)
        assert display.size == (512, 512)
        assert small.size == (128, 128)
        for image in (master, display, small):
            assert image.mode == "RGBA"
        # The circle leaves the corners transparent and the centre opaque.
        assert _alpha(display, (0, 0)) == 0
        assert _alpha(display, (256, 256)) == 255
        assert _alpha(master, (0, 0)) == 255

    def test_when_first_logo_keeps_circle_should_audit_only_logo(self) -> None:
        set_company_logo(actor=_admin(), image=logo_upload(size=1024))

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
        set_company_logo(actor=_admin(), image=logo_upload(size=1024), shape="square")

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

    def test_when_replacing_should_keep_previous_version_and_audit_v1_to_v2(
        self,
    ) -> None:
        admin = _admin()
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
            actor=_admin(),
            image=logo_upload(size=1024, format_=format_),
        )

        assert logo.has_logo
        assert _stored_image(logo.master.name).format == "PNG"

    @pytest.mark.parametrize("side", [512, 1024])
    def test_when_side_is_at_the_boundary_should_accept(self, side: int) -> None:
        logo = set_company_logo(actor=_admin(), image=logo_upload(size=side))

        assert _stored_image(logo.master.name).size == (1024, 1024)

    @pytest.mark.parametrize("shape", ["square", "rounded", "circle"])
    def test_when_shape_applied_should_mask_display_corners(self, shape: str) -> None:
        logo = set_company_logo(
            actor=_admin(),
            image=logo_upload(size=1024),
            shape=shape,
        )
        display = _stored_image(logo.display.name)

        corner_alpha = _alpha(display, (0, 0))
        assert _alpha(display, (256, 256)) == 255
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

        logo = set_company_logo(actor=_admin(), image=upload)

        stored = _stored_image(logo.master.name)
        assert stored.format == "PNG"
        assert dict(stored.getexif()) == {}
        assert len(_files_under(media_root)) == 3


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
        vendor = cast(User, VendorFactory())

        with pytest.raises(CompanyLogoPermissionDeniedError):
            set_company_logo(actor=vendor, image=logo_upload())

        assert CompanyLogoVersion.objects.count() == 0
        assert _files_under(media_root) == []

    def test_when_shape_is_unknown_should_reject_before_processing(
        self, media_root: Path
    ) -> None:
        with pytest.raises(InvalidCompanyLogoShapeError):
            set_company_logo(
                actor=_admin(),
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
            set_company_logo(actor=_admin(), image=upload)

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
            set_company_logo(actor=_admin(), image=logo_upload(size=size))

        assert _logo().version == 0
        assert CompanyLogoVersion.objects.count() == 0
        assert _files_under(media_root) == []

    def test_when_image_is_animated_should_reject(self, media_root: Path) -> None:
        with pytest.raises(InvalidCompanyLogoError):
            set_company_logo(actor=_admin(), image=animated_webp_upload())

        assert _logo().version == 0
        assert _files_under(media_root) == []

    def test_when_image_is_fully_transparent_should_reject(
        self, media_root: Path
    ) -> None:
        with pytest.raises(InvalidCompanyLogoError):
            set_company_logo(actor=_admin(), image=transparent_logo_upload())

        assert _logo().version == 0
        assert _files_under(media_root) == []


class TestSetCompanyLogoFailures:
    """Storage and database failures leave the live identity untouched."""

    def test_when_a_variant_write_fails_should_clean_and_keep_previous(
        self, failing_storage: Path
    ) -> None:
        with pytest.raises(CompanyLogoStorageError):
            set_company_logo(actor=_admin(), image=logo_upload())

        assert _logo().version == 0
        assert _logo().has_logo is False
        assert CompanyLogoVersion.objects.count() == 0
        assert not AuditLog.objects.filter(
            action=AuditLog.Action.COMPANY_LOGO_UPDATED
        ).exists()
        assert _files_under(failing_storage) == []

    def test_when_database_fails_after_writing_should_leave_orphans_and_retry(
        self, media_root: Path
    ) -> None:
        admin = _admin()
        first = set_company_logo(actor=admin, image=logo_upload(size=1024))
        first_names = (first.master.name, first.display.name, first.small.name)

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
        assert (current.master.name, current.display.name, current.small.name) == (
            first_names
        )
        assert CompanyLogoVersion.objects.count() == 1
        assert (
            AuditLog.objects.filter(action=AuditLog.Action.COMPANY_LOGO_UPDATED).count()
            == 1
        )
        # The rolled-back attempt left its three files under a token no version
        # row references; the previous version still serves its own files.
        assert len(_files_under(media_root)) == 6

        recovered = set_company_logo(actor=admin, image=logo_upload(size=512))
        recovered.refresh_from_db()

        assert recovered.version == 2
        assert CompanyLogoVersion.objects.count() == 2
        assert CompanyLogoVersion.objects.filter(version=2).exists()
        assert len(_files_under(media_root)) == 9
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
        logo = set_company_logo(actor=_admin(), image=logo_upload())
        version = CompanyLogoVersion.objects.get(version=1)
        master_name = logo.master.name
        display_name = logo.display.name
        small_name = logo.small.name
        assert master_name is not None
        assert display_name is not None
        assert small_name is not None

        assert master_name.endswith("/master_real.png")
        assert display_name.endswith("/display_real.png")
        assert small_name.endswith("/small_real.png")
        assert version.master_name == master_name
        assert default_storage.exists(master_name)
        assert _stored_image(master_name).size == (1024, 1024)
