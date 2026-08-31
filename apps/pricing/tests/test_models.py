"""Tests for the pricing domain models."""

import pytest
from django.db import IntegrityError, transaction

from apps.pricing.models import (
    DEFAULT_PRICELIST_NAME,
    MIN_PRICE,
    PriceList,
    PriceListItem,
)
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

    def test_is_active_when_created_should_be_true(self) -> None:
        """A PriceList is active by default (soft-deactivation opt-out)."""
        price_list = PriceList(name="Lista B")
        assert price_list.is_active is True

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
        product = Product(name="Papas Lim�n")
        item = PriceListItem(price_list=price_list, product=product, price=1500)
        assert str(item) == "Lista A - Papas Lim�n: 1500"

    @pytest.mark.django_db
    def test_same_product_in_same_list_should_be_rejected(self) -> None:
        """The unique (price_list, product) constraint must reject duplicates."""
        price_list = PriceList.objects.create(name="Lista A")
        product = Product.objects.create(name="Papas Lim�n")
        PriceListItem.objects.create(price_list=price_list, product=product, price=1500)
        with pytest.raises(IntegrityError), transaction.atomic():
            PriceListItem.objects.create(
                price_list=price_list, product=product, price=2000
            )

    @pytest.mark.django_db
    def test_same_product_in_different_list_should_be_allowed(self) -> None:
        """The same product may appear in different price lists."""
        list_a = PriceList.objects.create(name="Lista A")
        list_b = PriceList.objects.create(name="Lista B")
        product = Product.objects.create(name="Papas Lim�n")
        PriceListItem.objects.create(price_list=list_a, product=product, price=1500)
        PriceListItem.objects.create(price_list=list_b, product=product, price=1600)
        assert PriceListItem.objects.filter(product=product).count() == 2

    @pytest.mark.django_db
    def test_different_products_in_same_list_should_be_allowed(self) -> None:
        """Different products can be priced together in one list."""
        price_list = PriceList.objects.create(name="Lista A")
        first = Product.objects.create(name="Papas Uno")
        second = Product.objects.create(name="Papas Dos")
        PriceListItem.objects.create(price_list=price_list, product=first, price=1500)
        PriceListItem.objects.create(price_list=price_list, product=second, price=1800)
        assert PriceListItem.objects.filter(price_list=price_list).count() == 2

    @pytest.mark.django_db
    def test_deleting_pricelist_should_cascade_delete_items(self) -> None:
        """Deleting a PriceList removes its items via CASCADE."""
        price_list = PriceList.objects.create(name="Lista A")
        product = Product.objects.create(name="Papas Uno")
        item = PriceListItem.objects.create(
            price_list=price_list, product=product, price=1500
        )
        price_list.delete()
        assert not PriceListItem.objects.filter(pk=item.pk).exists()
        assert Product.objects.filter(pk=product.pk).exists()

    @pytest.mark.django_db
    def test_deleting_product_should_cascade_delete_items(self) -> None:
        """Deleting a Product removes its price entries via CASCADE."""
        price_list = PriceList.objects.create(name="Lista A")
        product = Product.objects.create(name="Papas Uno")
        item = PriceListItem.objects.create(
            price_list=price_list, product=product, price=1500
        )
        product.delete()
        assert not PriceListItem.objects.filter(pk=item.pk).exists()
        assert PriceList.objects.filter(pk=price_list.pk).exists()

    @pytest.mark.django_db
    def test_price_should_be_stored_as_integer(self) -> None:
        """PriceListItem.price should round-trip as an int, never a float."""
        price_list = PriceList.objects.create(name="Lista A")
        product = Product.objects.create(name="Papas Lim�n")
        item = PriceListItem.objects.create(
            price_list=price_list, product=product, price=1500
        )
        item.refresh_from_db()
        assert item.price == 1500
        assert isinstance(item.price, int)

    @pytest.mark.django_db
    def test_price_below_minimum_should_be_rejected_by_check_constraint(self) -> None:
        """A price below the 50-COP minimum must violate the DB check constraint."""
        price_list = PriceList.objects.create(name="Lista A")
        product = Product.objects.create(name="Papas Lim�n")
        with pytest.raises(IntegrityError), transaction.atomic():
            PriceListItem.objects.create(
                price_list=price_list, product=product, price=49
            )

    @pytest.mark.django_db
    def test_price_at_minimum_should_be_accepted_by_check_constraint(self) -> None:
        """A price exactly at the minimum passes the DB check constraint."""
        price_list = PriceList.objects.create(name="Lista A")
        product = Product.objects.create(name="Papas Lim�n")
        item = PriceListItem.objects.create(
            price_list=price_list, product=product, price=MIN_PRICE
        )
        item.refresh_from_db()
        assert item.price == MIN_PRICE


class TestPriceListDefaultInvariant:
    """Tests for the 'exactly one default list' invariant at the DB level."""

    @pytest.mark.django_db
    def test_initialized_system_should_have_exactly_one_default(self) -> None:
        """After init the bootstrap migration leaves exactly one default."""
        assert PriceList.objects.filter(is_default=True).count() == 1
        assert PriceList.objects.get(is_default=True).name == DEFAULT_PRICELIST_NAME

    @pytest.mark.django_db
    def test_initial_default_should_have_no_items(self) -> None:
        """The bootstrap default starts empty; items are added by Administrators."""
        default = PriceList.objects.get(is_default=True)
        assert default.items.count() == 0

    @pytest.mark.django_db
    def test_initial_default_should_have_valid_uuid_and_timestamps(self) -> None:
        """The bootstrap default carries a UUIDv7 pk and an auto-created timestamp."""
        default = PriceList.objects.get(is_default=True)
        assert default.pk.version == 7
        assert default.created_at is not None

    @pytest.mark.django_db
    def test_initial_default_should_be_active(self) -> None:
        """The bootstrap default must be usable (is_active=True) after init."""
        default = PriceList.objects.get(is_default=True)
        assert default.is_active is True

    @pytest.mark.django_db
    def test_second_default_row_should_be_rejected_by_partial_unique_index(
        self,
    ) -> None:
        """The partial unique index rejects a second default (concurrency guard)."""
        with pytest.raises(IntegrityError), transaction.atomic():
            PriceList.objects.create(name="Lista B", is_default=True)
        assert PriceList.objects.filter(is_default=True).count() == 1

    @pytest.mark.django_db
    def test_adding_normal_lists_should_keep_exactly_one_default(self) -> None:
        """Adding non-default lists must never duplicate or drop the default."""
        PriceList.objects.create(name="Lista B")
        PriceList.objects.create(name="Lista C")
        assert PriceList.objects.count() == 3
        assert PriceList.objects.filter(is_default=True).count() == 1
