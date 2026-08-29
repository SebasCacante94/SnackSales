"""Tests for the pricing domain services."""

from decimal import Decimal

import pytest

from apps.pricing.exceptions import (
    DuplicateDefaultPriceListError,
    DuplicatePriceListItemError,
    PriceListNameRequiredError,
)
from apps.pricing.models import PriceList, PriceListItem
from apps.pricing.services import (
    add_pricelist_item,
    create_pricelist,
    set_default_pricelist,
)
from apps.products.models import Product


class TestCreatePriceList:
    """Tests for create_pricelist."""

    @pytest.mark.django_db
    def test_create_with_name_should_be_persisted(self) -> None:
        """create_pricelist should persist a PriceList with the given name."""
        price_list = create_pricelist(name="Lista General")
        assert PriceList.objects.filter(pk=price_list.pk).exists()
        assert price_list.name == "Lista General"

    @pytest.mark.django_db
    def test_create_default_should_be_false_by_default(self) -> None:
        """A created list should not be default unless requested."""
        price_list = create_pricelist(name="Lista B")
        assert price_list.is_default is False

    @pytest.mark.django_db
    def test_create_with_code_should_persist_it(self) -> None:
        """An optional code should be stored on the created list."""
        price_list = create_pricelist(name="Lista A", code="PL-001")
        price_list.refresh_from_db()
        assert price_list.code == "PL-001"

    @pytest.mark.django_db
    def test_create_should_strip_surrounding_whitespace(self) -> None:
        """create_pricelist should trim name and code whitespace."""
        price_list = create_pricelist(name="  Lista A  ", code="  PL-001  ")
        assert price_list.name == "Lista A"
        assert price_list.code == "PL-001"

    @pytest.mark.django_db
    def test_create_with_blank_name_should_raise(self) -> None:
        """A blank or whitespace-only name must be rejected."""
        with pytest.raises(PriceListNameRequiredError):
            create_pricelist(name="   ")
        assert PriceList.objects.count() == 0

    @pytest.mark.django_db
    def test_create_as_default_when_no_other_default_should_succeed(self) -> None:
        """The first default list can be created without conflict."""
        price_list = create_pricelist(name="Lista General", is_default=True)
        assert price_list.is_default is True

    @pytest.mark.django_db
    def test_create_as_default_when_other_default_exists_should_raise(self) -> None:
        """Creating a second default when one already exists must be rejected."""
        create_pricelist(name="Lista General", is_default=True)
        with pytest.raises(DuplicateDefaultPriceListError):
            create_pricelist(name="Lista Secundaria", is_default=True)
        assert PriceList.objects.filter(is_default=True).count() == 1


class TestSetDefaultPriceList:
    """Tests for set_default_pricelist."""

    @pytest.mark.django_db
    def test_set_first_default_should_enable_flag(self) -> None:
        """Setting a list as default when none exists should enable the flag."""
        price_list = create_pricelist(name="Lista A")
        set_default_pricelist(price_list)
        price_list.refresh_from_db()
        assert price_list.is_default is True

    @pytest.mark.django_db
    def test_set_default_should_unset_previous_default(self) -> None:
        """Marking a new default must unset the previous one (only one default)."""
        first = create_pricelist(name="Lista A", is_default=True)
        second = create_pricelist(name="Lista B")
        set_default_pricelist(second)
        first.refresh_from_db()
        second.refresh_from_db()
        assert second.is_default is True
        assert first.is_default is False
        assert PriceList.objects.filter(is_default=True).count() == 1

    @pytest.mark.django_db
    def test_set_default_when_already_default_should_stay_default(self) -> None:
        """Setting the current default again should leave exactly one default."""
        price_list = create_pricelist(name="Lista A", is_default=True)
        set_default_pricelist(price_list)
        assert PriceList.objects.filter(is_default=True).count() == 1
        assert PriceList.objects.get(pk=price_list.pk).is_default is True


class TestAddPriceListItem:
    """Tests for add_pricelist_item."""

    def _make_list_and_product(self) -> tuple[PriceList, Product]:
        """Create and return a non-default list and an active product."""
        price_list = create_pricelist(name="Lista A")
        product = Product.objects.create(name="Papas Limón")
        return price_list, product

    @pytest.mark.django_db
    def test_add_item_should_persist_price(self) -> None:
        """add_pricelist_item should store a PriceListItem with the given price."""
        price_list, product = self._make_list_and_product()
        item = add_pricelist_item(price_list, product, Decimal("1500.00"))
        assert item.price_list_id == price_list.pk
        assert item.product_id == product.pk
        assert item.price == Decimal("1500.00")
        assert PriceListItem.objects.filter(pk=item.pk).exists()

    @pytest.mark.django_db
    def test_add_item_should_accept_string_price(self) -> None:
        """A numeric string price should be normalised to a Decimal."""
        price_list, product = self._make_list_and_product()
        item = add_pricelist_item(price_list, product, "1500.00")
        assert item.price == Decimal("1500.00")

    @pytest.mark.django_db
    def test_add_duplicate_item_in_same_list_should_raise(self) -> None:
        """Adding the same product twice to one list must raise a domain error."""
        price_list, product = self._make_list_and_product()
        add_pricelist_item(price_list, product, Decimal("1500.00"))
        with pytest.raises(DuplicatePriceListItemError):
            add_pricelist_item(price_list, product, Decimal("2000.00"))
        assert PriceListItem.objects.filter(price_list=price_list).count() == 1

    @pytest.mark.django_db
    def test_add_same_product_to_other_list_should_succeed(self) -> None:
        """The same product may be priced in different lists."""
        price_list_a = create_pricelist(name="Lista A")
        price_list_b = create_pricelist(name="Lista B")
        product = Product.objects.create(name="Papas Limón")
        add_pricelist_item(price_list_a, product, Decimal("1500.00"))
        add_pricelist_item(price_list_b, product, Decimal("1600.00"))
        assert PriceListItem.objects.filter(product=product).count() == 2
