"""Model-level guarantees of the company identity persistence (ADR 0019)."""

from __future__ import annotations

import uuid
from typing import cast

import pytest
from django.db import IntegrityError, transaction

from apps.company.models import (
    COMPANY_LOGO_ID,
    CompanyLogo,
    CompanyLogoVersion,
)
from apps.company.tests.factories import CompanyLogoVersionFactory

pytestmark = pytest.mark.django_db


class TestCompanyLogoSingleton:
    """One fixed-UUID row, created by migration and never recreated."""

    def test_when_migrated_should_exist_without_logo_and_circular(self) -> None:
        logo = CompanyLogo.objects.get(pk=COMPANY_LOGO_ID)

        assert CompanyLogo.objects.count() == 1
        assert logo.id == COMPANY_LOGO_ID
        assert logo.version == 0
        assert logo.shape == "circle"
        assert logo.has_logo is False
        assert logo.has_site_icons is False
        assert not logo.master
        assert not logo.display
        assert not logo.small
        assert not logo.site_icon_32
        assert not logo.site_icon_ico
        assert not logo.apple_touch_icon
        assert logo.updated_at is None

    def test_when_creating_a_second_row_should_violate_the_check(self) -> None:
        """No code path may invent a second identity row."""
        with pytest.raises(IntegrityError), transaction.atomic():
            CompanyLogo.objects.create(id=uuid.uuid4())

    def test_when_creating_the_default_id_again_should_violate_the_key(self) -> None:
        with pytest.raises(IntegrityError), transaction.atomic():
            CompanyLogo.objects.create()

    def test_has_logo_when_one_variant_is_missing_should_be_false(self) -> None:
        logo = CompanyLogo.objects.get(pk=COMPANY_LOGO_ID)
        logo.master = "company/logo/token/master.png"
        logo.display = "company/logo/token/display.png"

        assert logo.has_logo is False

    def test_has_site_icons_when_only_two_are_present_should_be_false(self) -> None:
        """A legacy or partial row is not a complete Site icon set."""
        logo = CompanyLogo.objects.get(pk=COMPANY_LOGO_ID)
        logo.master = "company/logo/token/master.png"
        logo.display = "company/logo/token/display.png"
        logo.small = "company/logo/token/small.png"
        logo.site_icon_32 = "company/logo/token/site_icon_32.png"
        logo.site_icon_ico = "company/logo/token/site_icon.ico"

        assert logo.has_logo is True
        assert logo.has_site_icons is False


class TestCompanyLogoVersion:
    """The version row keeps the real names, token and creation date."""

    def test_when_created_should_capture_the_six_real_names(self) -> None:
        version = cast(CompanyLogoVersion, CompanyLogoVersionFactory(version=1))

        assert version.version == 1
        assert version.token
        assert version.master_name == f"company/logo/{version.token}/master.png"
        assert version.display_name == f"company/logo/{version.token}/display.png"
        assert version.small_name == f"company/logo/{version.token}/small.png"
        assert (
            version.site_icon_32_name
            == f"company/logo/{version.token}/site_icon_32.png"
        )
        assert (
            version.site_icon_ico_name == f"company/logo/{version.token}/site_icon.ico"
        )
        assert (
            version.apple_touch_icon_name
            == f"company/logo/{version.token}/apple_touch_icon.png"
        )
        assert version.created_at is not None

    def test_when_created_without_site_icons_should_keep_empty_names(self) -> None:
        """The migration and the factory allow the pre-ADR-0022 shape."""
        version = cast(
            CompanyLogoVersion,
            CompanyLogoVersionFactory(
                version=2,
                site_icon_32_name="",
                site_icon_ico_name="",
                apple_touch_icon_name="",
            ),
        )

        assert version.master_name
        assert version.site_icon_32_name == ""
        assert version.site_icon_ico_name == ""
        assert version.apple_touch_icon_name == ""

    def test_when_versions_repeat_should_reject_the_duplicate(self) -> None:
        CompanyLogoVersionFactory(version=7)

        with pytest.raises(IntegrityError), transaction.atomic():
            CompanyLogoVersionFactory(version=7)
