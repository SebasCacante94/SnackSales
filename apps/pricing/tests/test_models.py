"""Tests for the pricing domain models."""

from apps.pricing.models import PriceList, PriceListItem
from apps.products.models import Product


class TestPriceListModel:
    """Tests for the PriceList model."""

    def test_str_when_not_default_should_return_name_without_suffix(self) -> None:
        """PriceList.__str__ should return name without suffix when not default."""
        price_list = PriceList(name="Lista General")
        assert str(price_list) == "Lista General"

    def test_str_when_default_should_include_default_suffix(self) -> None:
        """PriceList.__str__ should include default suffix when is_default is True."""
        price_list = PriceList(name="Lista General", is_default=True)
        assert str(price_list) == "Lista General (predeterminada)"

    def test_is_default_when_created_should_be_false(self) -> None:
        """A new PriceList should not be default by default."""
        price_list = PriceList(name="Lista B")
        assert price_list.is_default is False


class TestPriceListItemModel:
    """Tests for the PriceListItem model."""

    def test_str_should_show_list_product_and_price(self) -> None:
        """PriceListItem.__str__ should show list, product, and price."""
        price_list = PriceList(name="Lista A")
        product = Product(name="Papas Limón", price="1500.00")
        item = PriceListItem(price_list=price_list, product=product, price="1500.00")
        assert str(item) == "Lista A - Papas Limón: 1500.00"
