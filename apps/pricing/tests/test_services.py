"""Tests for the pricing domain services."""

from typing import Any, cast

import pytest

from apps.pricing.exceptions import (
    DuplicateDefaultPriceListError,
    DuplicatePriceListItemError,
    NonIntegerPriceError,
    PriceBelowMinimumError,
    PriceListNameRequiredError,
)
from apps.pricing.models import (
    DEFAULT_PRICELIST_NAME,
    PriceList,
    PriceListItem,
)
from apps.pricing.services import (
    add_pricelist_item,
    create_pricelist,
    set_default_pricelist,
    update_pricelist,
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
        assert PriceList.objects.count() == 1

    @pytest.mark.django_db
    def test_create_normal_list_should_keep_exactly_one_default(self) -> None:
        """Creating a normal list must leave exactly one default (the seed)."""
        create_pricelist(name="Lista A")
        create_pricelist(name="Lista B")
        assert PriceList.objects.filter(is_default=True).count() == 1
        assert PriceList.objects.get(is_default=True).name == DEFAULT_PRICELIST_NAME

    @pytest.mark.django_db
    def test_create_as_default_when_system_initialized_should_raise(self) -> None:
        """Creating with is_default=True is rejected once the system is initialized."""
        with pytest.raises(DuplicateDefaultPriceListError):
            create_pricelist(name="Lista General", is_default=True)
        assert PriceList.objects.filter(is_default=True).count() == 1


class TestSetDefaultPriceList:
    """Tests for set_default_pricelist."""

    def _current_default(self) -> PriceList:
        """Return the single default PriceList present in the seeding."""
        return PriceList.objects.get(is_default=True)

    @pytest.mark.django_db
    def test_promote_should_make_list_the_only_default(self) -> None:
        """Promoting a list makes it default and drops the previous default."""
        previous = self._current_default()
        promoted = create_pricelist(name="Lista A")
        set_default_pricelist(promoted)
        previous.refresh_from_db()
        promoted.refresh_from_db()
        assert promoted.is_default is True
        assert previous.is_default is False
        assert PriceList.objects.filter(is_default=True).count() == 1

    @pytest.mark.django_db
    def test_promote_should_unset_previous_default(self) -> None:
        """Marking a new default must unset the previous one (only one default)."""
        first = self._current_default()
        second = create_pricelist(name="Lista B")
        set_default_pricelist(second)
        first.refresh_from_db()
        second.refresh_from_db()
        assert second.is_default is True
        assert first.is_default is False
        assert PriceList.objects.filter(is_default=True).count() == 1

    @pytest.mark.django_db
    def test_promote_when_already_default_should_be_idempotent(self) -> None:
        """Promoting the current default again must leave exactly one default."""
        price_list = self._current_default()
        result = set_default_pricelist(price_list)
        assert result.pk == price_list.pk
        assert PriceList.objects.filter(is_default=True).count() == 1
        assert PriceList.objects.get(pk=price_list.pk).is_default is True

    @pytest.mark.django_db
    def test_promote_same_default_twice_should_not_change_state(self) -> None:
        """Calling set_default_pricelist twice on the same default changes nothing."""
        price_list = self._current_default()
        before_name = price_list.name
        set_default_pricelist(price_list)
        set_default_pricelist(price_list)
        assert PriceList.objects.filter(is_default=True).count() == 1
        assert PriceList.objects.get(is_default=True).name == before_name

    @pytest.mark.django_db
    def test_promote_should_never_leave_zero_defaults(self) -> None:
        """A normal service operation can never leave the DB without a default."""
        current = self._current_default()
        lists = [create_pricelist(name=f"Lista {i}") for i in range(3)]
        set_default_pricelist(lists[0])
        assert PriceList.objects.filter(is_default=True).count() == 1
        set_default_pricelist(lists[1])
        set_default_pricelist(lists[2])
        set_default_pricelist(current)
        assert PriceList.objects.filter(is_default=True).count() == 1


class TestAddPriceListItem:
    """Tests for add_pricelist_item."""

    def _make_list_and_product(self) -> tuple[PriceList, Product]:
        """Create and return a non-default list and an active product."""
        price_list = create_pricelist(name="Lista A")
        product = Product.objects.create(name="Papas Limón")
        return price_list, product

    @pytest.mark.django_db
    def test_add_integer_price_should_persist(self) -> None:
        """A whole-number price should be stored as an int, with no precision loss."""
        price_list, product = self._make_list_and_product()
        item = add_pricelist_item(price_list, product, 1500)
        assert item.price_list_id == price_list.pk
        assert item.product_id == product.pk
        assert item.price == 1500
        assert isinstance(item.price, int)
        assert PriceListItem.objects.filter(pk=item.pk).exists()

    @pytest.mark.django_db
    def test_add_integer_string_price_should_be_normalised_to_int(self) -> None:
        """An integer string should be normalised to an int before persisting."""
        price_list, product = self._make_list_and_product()
        item = add_pricelist_item(price_list, product, "1500")
        assert item.price == 1500
        assert isinstance(item.price, int)

    @pytest.mark.django_db
    def test_add_string_with_surrounding_whitespace_should_be_accepted(self) -> None:
        """A whole number with surrounding whitespace should still be accepted."""
        price_list, product = self._make_list_and_product()
        item = add_pricelist_item(price_list, product, "  1250  ")
        assert item.price == 1250

    @pytest.mark.django_db
    def test_add_whole_value_string_with_zero_cents_should_be_accepted(self) -> None:
        """``\"1250.00\"`` is a whole-peso value, so it is accepted as 1250."""
        price_list, product = self._make_list_and_product()
        item = add_pricelist_item(price_list, product, "1250.00")
        assert item.price == 1250
        assert isinstance(item.price, int)

    @pytest.mark.django_db
    def test_add_minimum_price_should_be_accepted(self) -> None:
        """A price exactly at the 50-COP minimum is accepted."""
        price_list, product = self._make_list_and_product()
        item = add_pricelist_item(price_list, product, 50)
        assert item.price == 50

    @pytest.mark.django_db
    def test_add_price_below_minimum_should_raise(self) -> None:
        """A price below the 50-COP minimum must be rejected by the service."""
        price_list, product = self._make_list_and_product()
        for price in (49, 0, -5):
            with pytest.raises(PriceBelowMinimumError):
                add_pricelist_item(price_list, product, price)
        assert PriceListItem.objects.count() == 0

    @pytest.mark.django_db
    def test_add_fractional_decimal_string_should_be_rejected(self) -> None:
        """Fractional prices must be rejected, never rounded or truncated."""
        price_list, product = self._make_list_and_product()
        for price in ("50.50", "1250.99", "75.5"):
            with pytest.raises(NonIntegerPriceError):
                add_pricelist_item(price_list, product, price)
        assert PriceListItem.objects.count() == 0
        assert PriceListItem.objects.filter(price__gt=0).count() == 0

    @pytest.mark.django_db
    def test_add_fractional_string_above_minimum_should_not_be_rounded(self) -> None:
        """A value like 1250.99 must not be silently rounded to 1251."""
        price_list, product = self._make_list_and_product()
        with pytest.raises(NonIntegerPriceError):
            add_pricelist_item(price_list, product, "1250.99")
        assert not PriceListItem.objects.filter(product=product).exists()

    @pytest.mark.django_db
    def test_add_float_price_should_be_rejected(self) -> None:
        """A float, even an integral one, is out of the service contract."""
        price_list, product = self._make_list_and_product()
        with pytest.raises(NonIntegerPriceError):
            add_pricelist_item(price_list, product, cast(Any, 1250.0))

    @pytest.mark.django_db
    def test_add_decimal_object_should_be_rejected(self) -> None:
        """A Decimal, even ``Decimal("1250.00")``, is out of the service contract."""
        from decimal import Decimal

        price_list, product = self._make_list_and_product()
        with pytest.raises(NonIntegerPriceError):
            add_pricelist_item(price_list, product, cast(Any, Decimal("1250.00")))

    @pytest.mark.django_db
    def test_add_duplicate_item_in_same_list_should_raise(self) -> None:
        """Adding the same product twice to one list must raise a domain error."""
        price_list, product = self._make_list_and_product()
        add_pricelist_item(price_list, product, 1500)
        with pytest.raises(DuplicatePriceListItemError):
            add_pricelist_item(price_list, product, 2000)
        assert PriceListItem.objects.filter(price_list=price_list).count() == 1

    @pytest.mark.django_db
    def test_add_same_product_to_other_list_should_succeed(self) -> None:
        """The same product may be priced in different lists."""
        price_list_a = create_pricelist(name="Lista A")
        price_list_b = create_pricelist(name="Lista B")
        product = Product.objects.create(name="Papas Limón")
        add_pricelist_item(price_list_a, product, 1500)
        add_pricelist_item(price_list_b, product, 1600)
        assert PriceListItem.objects.filter(product=product).count() == 2

    @pytest.mark.django_db
    def test_add_price_round_trips_through_list_prices_without_loss(self) -> None:
        """Integer prices survive a DB round-trip without precision loss."""
        price_list, product = self._make_list_and_product()
        add_pricelist_item(price_list, product, 1250)
        persisted = PriceListItem.objects.get(price_list=price_list, product=product)
        assert persisted.price == 1250
        assert isinstance(persisted.price, int)


class TestUpdatePriceList:
    """Tests for update_pricelist."""

    @pytest.mark.django_db
    def test_update_should_change_name_and_code(self) -> None:
        """update_pricelist should persist a new name and code."""
        price_list = create_pricelist(name="Lista A", code="A")
        updated = update_pricelist(price_list, name="Lista Renombrada", code="B")
        refreshed = PriceList.objects.get(pk=price_list.pk)
        assert refreshed.name == "Lista Renombrada"
        assert refreshed.code == "B"
        assert updated.pk == price_list.pk

    @pytest.mark.django_db
    def test_update_should_strip_name_and_code_whitespace(self) -> None:
        """Surrounding whitespace on name and code is stripped before saving."""
        price_list = create_pricelist(name="Lista A")
        update_pricelist(price_list, name="  Lista Con Espacios  ", code="  X  ")
        refreshed = PriceList.objects.get(pk=price_list.pk)
        assert refreshed.name == "Lista Con Espacios"
        assert refreshed.code == "X"

    @pytest.mark.django_db
    def test_update_blank_name_should_raise_and_not_persist(self) -> None:
        """A blank (after stripping) name is rejected without changing the row."""
        price_list = create_pricelist(name="Lista A", code="A")
        with pytest.raises(PriceListNameRequiredError):
            update_pricelist(price_list, name="   ", code="B")
        refreshed = PriceList.objects.get(pk=price_list.pk)
        assert refreshed.name == "Lista A"
        assert refreshed.code == "A"

    @pytest.mark.django_db
    def test_update_should_never_touch_default_flag(self) -> None:
        """Editing a list must not alter which list is default."""
        default = PriceList.objects.get(name=DEFAULT_PRICELIST_NAME)
        other = create_pricelist(name="Lista A")
        update_pricelist(other, name="Lista Renombrada", code="B")
        assert PriceList.objects.filter(is_default=True).get().pk == default.pk
        assert other.is_default is False
