"""Unit tests for the shared ``money`` presentation filter (``$ 1.250``).

The format is presentation only: an integer COP amount is rendered with the
peso sign, a space and dot thousands separators, and the stored value is never
changed nor routed through ``float`` (BR-011, BR-021). The coercion is shared
with the pricing boundary, so a fractional value is rejected rather than
silently truncated.
"""

import pytest

from apps.pricing.exceptions import NonIntegerPriceError
from apps.sales.templatetags.money import format_cop

pytestmark = pytest.mark.unit


class TestFormatCop:
    """The pure formatter produces the exact ``$ 1.250`` rendering."""

    def test_when_zero_should_render_without_separators(self) -> None:
        assert format_cop(0) == "$ 0"

    def test_when_below_one_thousand_should_render_without_separators(self) -> None:
        assert format_cop(50) == "$ 50"

    def test_when_one_thousand_two_hundred_fifty_should_group_thousands(self) -> None:
        assert format_cop(1250) == "$ 1.250"

    def test_when_one_million_should_use_two_separators(self) -> None:
        assert format_cop(1000000) == "$ 1.000.000"

    def test_when_an_amount_is_long_should_group_every_three_digits(self) -> None:
        assert format_cop(123456789) == "$ 123.456.789"

    def test_when_a_whole_peso_string_should_be_accepted(self) -> None:
        assert format_cop("1500") == "$ 1.500"

    def test_when_a_whole_peso_decimal_string_should_be_accepted(self) -> None:
        assert format_cop("1250.00") == "$ 1.250"

    def test_when_the_value_is_a_float_should_be_rejected(self) -> None:
        with pytest.raises(NonIntegerPriceError):
            format_cop(1500.5)

    def test_when_the_amount_is_negative_should_prefix_the_peso_sign(
        self,
    ) -> None:
        """A fall reads as ``-$ 750``, never as ``$ -750``.

        The dashboard's deltas are the first amounts this filter has ever been
        asked to render below zero, and the minus belongs where the figure is
        spoken: in front of the peso sign, with the rest of the format intact.
        """
        assert format_cop(-750) == "-$ 750"

    def test_when_a_negative_amount_is_long_should_group_and_sign_alike(
        self,
    ) -> None:
        assert format_cop(-1250000) == "-$ 1.250.000"

    def test_when_formatting_an_integer_should_not_mutate_it(self) -> None:
        value = 1500
        assert format_cop(value) == "$ 1.500"
        assert value == 1500
        assert isinstance(value, int)
