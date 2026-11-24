"""Unit tests for the logo retention and public-cache arithmetic."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.company.retention import (
    LOGO_CACHE_MAX_SECONDS,
    LOGO_CACHE_SAFETY_SECONDS,
    LOGO_RETENTION_DAYS,
    public_asset_cache_control,
    public_logo_max_age,
)

pytestmark = pytest.mark.unit

NOW = timezone.now()


class TestPublicLogoMaxAge:
    """The advertised cache never outlives the retained version."""

    def test_when_version_is_fresh_should_cap_at_one_year(self) -> None:
        assert (
            public_logo_max_age(NOW, now=NOW)
            == LOGO_CACHE_MAX_SECONDS
            == 365 * 24 * 60 * 60
        )

    def test_when_version_is_old_should_keep_only_the_remaining_time(self) -> None:
        created_at = NOW - timedelta(days=LOGO_RETENTION_DAYS - 1)

        assert public_logo_max_age(created_at, now=NOW) == (
            24 * 60 * 60 - LOGO_CACHE_SAFETY_SECONDS
        )

    def test_when_version_is_at_the_retention_edge_should_answer_zero(self) -> None:
        created_at = NOW - timedelta(days=LOGO_RETENTION_DAYS)

        assert public_logo_max_age(created_at, now=NOW) == 0

    def test_when_version_is_past_the_retention_should_answer_zero(self) -> None:
        created_at = NOW - timedelta(days=LOGO_RETENTION_DAYS + 10)

        assert public_logo_max_age(created_at, now=NOW) == 0

    def test_when_only_the_safety_margin_remains_should_answer_zero(self) -> None:
        created_at = NOW - timedelta(
            days=LOGO_RETENTION_DAYS,
            seconds=-LOGO_CACHE_SAFETY_SECONDS,
        )

        assert public_logo_max_age(created_at, now=NOW) == 0


class TestPublicAssetCacheControl:
    """The public logo and the versioned Site icon share one header."""

    def test_when_version_is_fresh_should_advertise_immutable_one_year(
        self,
    ) -> None:
        assert (
            public_asset_cache_control(NOW, now=NOW)
            == f"public, max-age={LOGO_CACHE_MAX_SECONDS}, immutable"
        )

    def test_when_version_is_expired_should_answer_no_store(self) -> None:
        created_at = NOW - timedelta(days=LOGO_RETENTION_DAYS)

        assert public_asset_cache_control(created_at, now=NOW) == "no-store"
