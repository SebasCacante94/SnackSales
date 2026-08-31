"""Fixtures for the customers tests."""

import pytest

from apps.pricing.models import PriceList


@pytest.fixture
def default_pricelist() -> PriceList:
    """Return the default PriceList created by the bootstrap migration."""
    return PriceList.objects.get(is_default=True)
