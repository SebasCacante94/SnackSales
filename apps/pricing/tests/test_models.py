"""Tests for the pricing domain models."""

from decimal import Decimal

import pytest
from django.db import IntegrityError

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

    @pytest.mark.django_db
    def test_code_when_created_without_value_should_be_empty(self) -> None:
        """A PriceList created without a code should default to an empty string."""
        price_list = PriceList.objects.create(name="Lista General")
        assert price_list.code == ""

    @pytest.mark.django_db
    def test_code_when_created_with_value_should_be_persisted(self) -> None:
        """An optional free-form code should be stored on the PriceList."""
        price_list = PriceList.objects.create(name="Lista General", code="P-100")
        price_list.refresh_from_db()
        assert price_list.code == "P-100"


class TestPriceListItemModel:
    """Tests for the PriceListItem model."""

    def test_str_should_show_list_product_and_price(self) -> None:
        """PriceListItem.__str__ should show list, product, and price."""
        price_list = PriceList(name="Lista A")
        product = Product(name="Papas Limón")
        item = PriceListItem(price_list=price_list, product=product, price="1500.00")
        assert str(item) == "Lista A - Papas Limón: 1500.00"

    @pytest.mark.django_db
    def test_same_product_in_same_list_should_be_rejected(self) -> None:
        """The unique (price_list, product) constraint must reject duplicates."""
        price_list = PriceList.objects.create(name="Lista A")
        product = Product.objects.create(name="Papas Limón")
        PriceListItem.objects.create(
            price_list=price_list, product=product, price="1500.00"
        )
        with pytest.raises(IntegrityError):
            PriceListItem.objects.create(
                price_list=price_list, product=product, price="2000.00"
            )

    @pytest.mark.django_db
    def test_same_product_in_different_list_should_be_allowed(self) -> None:
        """The same product may appear in different price lists."""
        list_a = PriceList.objects.create(name="Lista A")
        list_b = PriceList.objects.create(name="Lista B")
        product = Product.objects.create(name="Papas Limón")
        PriceListItem.objects.create(
            price_list=list_a, product=product, price="1500.00"
        )
        PriceListItem.objects.create(
            price_list=list_b, product=product, price="1600.00"
        )
        assert PriceListItem.objects.filter(product=product).count() == 2

    @pytest.mark.django_db
    def test_price_should_be_stored_as_decimal(self) -> None:
        """PriceListItem.price should round-trip as a Decimal, never a float."""
        price_list = PriceList.objects.create(name="Lista A")
        product = Product.objects.create(name="Papas Limón")
        item = PriceListItem.objects.create(
            price_list=price_list, product=product, price="1500.00"
        )
        item.refresh_from_db()
        assert item.price == Decimal("1500.00")
