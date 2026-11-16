"""Unit tests for the progressive company identity contract.

The navigation, login and receipt surfaces read ``company_identity()``; the
logo tickets extend this object without replacing its composition point, so
ticket 01 pins the zero state here. The no-database-read proof lives with the
context-processor seam in ``test_surfaces.py``.
"""

from __future__ import annotations

import pytest
from django.test import override_settings

from apps.company.identity import (
    DEFAULT_LOGO_SHAPE,
    CompanyIdentity,
    company_identity,
)

pytestmark = pytest.mark.unit


class TestCompanyIdentity:
    """The identity starts at the documented zero state."""

    def test_when_ticket_01_should_report_no_logo_version_zero(self) -> None:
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

    def test_when_overridden_with_spaces_should_return_the_normalized_name(
        self,
    ) -> None:
        with override_settings(COMPANY_NAME="  Snack   Sales  "):
            assert company_identity().name == "Snack Sales"
