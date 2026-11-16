"""Tests for the progressive company identity contract (ADR 0019).

The navigation, login and receipt surfaces read ``company_identity()``. Ticket
01 pinned the no-logo zero state; the logo ticket extends the same object and
adds exactly one database read (the singleton), never a second function or
context variable.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest
from django.test import override_settings

from apps.accounts.models import User
from apps.accounts.tests.factories import AdministratorFactory
from apps.company.identity import (
    DEFAULT_LOGO_SHAPE,
    CompanyIdentity,
    company_identity,
)
from apps.company.services import set_company_logo
from apps.company.tests.images import logo_upload

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _isolated_media(media_root: Path) -> None:
    """Keep a logo written by these tests out of the repository media root."""
    del media_root


def _admin() -> User:
    """Return a business Administrator allowed to set the logo."""
    return cast(User, AdministratorFactory())


class TestCompanyIdentityWithoutLogo:
    """The documented zero state still holds when no logo exists."""

    def test_when_no_logo_should_report_version_zero_circle_and_nulls(self) -> None:
        with override_settings(COMPANY_NAME="Snacho's"):
            identity = company_identity()

        assert identity == CompanyIdentity(
            name="Snacho's",
            initial="S",
            has_logo=False,
            shape=DEFAULT_LOGO_SHAPE,
            version=0,
            logo_url=None,
            logo_small_url=None,
            updated_at=None,
        )
        assert identity.shape == "circle"
        assert identity.fallback_shape_class == "rounded-full"

    def test_when_overridden_with_spaces_should_return_the_normalized_name(
        self,
    ) -> None:
        with override_settings(COMPANY_NAME="  Snack   Sales  "):
            assert company_identity().name == "Snack Sales"

    def test_when_composed_should_read_the_singleton_once(
        self, django_assert_num_queries: Any
    ) -> None:
        with django_assert_num_queries(1):
            company_identity()


class TestCompanyIdentityWithLogo:
    """The same object carries the current logo's fields and versioned URLs."""

    def test_when_logo_exists_should_report_shape_version_and_urls(self) -> None:
        logo = set_company_logo(
            actor=_admin(),
            image=logo_upload(size=1024),
            shape="rounded",
        )

        identity = company_identity()

        assert identity.has_logo is True
        assert identity.shape == "rounded"
        assert identity.version == logo.version == 1
        assert identity.logo_url is not None
        assert identity.logo_small_url is not None
        assert identity.logo_url.endswith("/empresa/logo/1/display/")
        assert identity.logo_small_url.endswith("/empresa/logo/1/small/")
        assert identity.updated_at is not None
        assert identity.fallback_shape_class == "rounded-[22%]"

    def test_when_composed_with_a_logo_should_still_read_once(
        self, django_assert_num_queries: Any
    ) -> None:
        set_company_logo(actor=_admin(), image=logo_upload())

        with django_assert_num_queries(1):
            identity = company_identity()

        assert identity.has_logo is True
