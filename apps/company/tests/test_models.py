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
        assert not logo.master
        assert not logo.display
        assert not logo.small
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


class TestCompanyLogoVersion:
    """The version row keeps the real names, token and creation date."""

    def test_when_created_should_capture_the_three_real_names(self) -> None:
        version = cast(CompanyLogoVersion, CompanyLogoVersionFactory(version=1))

        assert version.version == 1
        assert version.token
        assert version.master_name == f"company/logo/{version.token}/master.png"
        assert version.display_name == f"company/logo/{version.token}/display.png"
        assert version.small_name == f"company/logo/{version.token}/small.png"
        assert version.created_at is not None

    def test_when_versions_repeat_should_reject_the_duplicate(self) -> None:
        CompanyLogoVersionFactory(version=7)

        with pytest.raises(IntegrityError), transaction.atomic():
            CompanyLogoVersionFactory(version=7)
