"""Unit tests for the dashboard's variation-tone filter (UIX-107).

The service owns whether a movement exists and how large it is; this filter
owns only the class list the card prints. Pinning the four states here keeps
the colour mapping independent of a rendered page and makes the two neutral
cases - a real zero and "no previous data" - explicitly the same tone.
"""

import pytest
from django.template import engines

from apps.reports.services import NO_PERCENT, SalesChange
from apps.reports.templatetags.indicators import change_tone

pytestmark = pytest.mark.unit


def _change(delta: int, percent: str) -> SalesChange:
    """Build one movement without going through the aggregation."""
    return SalesChange(delta=delta, percent=percent)


class TestLibraryRegistration:
    """BUG-108: the engine must discover the library, not just import it.

    A process that started before ``indicators.py`` existed keeps its cached
    library registry and answers ``TemplateSyntaxError`` on ``{% load %}``.
    This pins the discovery path in a fresh test process - which also requires
    ``apps.reports`` to stay in ``INSTALLED_APPS`` and ``templatetags`` to stay
    a package - so a packaging regression fails here instead of on ``/panel/``.
    """

    def test_should_be_registered_with_the_django_engine(self) -> None:
        library = engines["django"].engine.template_libraries.get("indicators")

        assert library is not None, "the Django engine did not discover indicators"
        assert "change_tone" in (library.filters or {})


class TestChangeTone:
    """Each state answers exactly one class list."""

    def test_a_rise_should_be_emerald(self) -> None:
        assert change_tone(_change(1250, "+150,0 %")) == (
            "text-emerald-600 font-medium"
        )

    def test_a_fall_should_be_red(self) -> None:
        assert change_tone(_change(-750, "-75,0 %")) == "text-red-600 font-medium"

    def test_a_real_zero_should_be_neutral_gray(self) -> None:
        assert change_tone(_change(0, "+0,0 %")) == "text-gray-400"

    def test_no_previous_data_should_be_neutral_gray_even_with_a_delta(self) -> None:
        """The delta exists as a fact; the card suppresses it in this state.

        ``_sales_change(1250, 0)`` answers a positive delta with no percentage,
        so the tone must follow ``has_comparison`` and not the delta's sign.
        """
        assert change_tone(_change(1250, NO_PERCENT)) == "text-gray-400"
