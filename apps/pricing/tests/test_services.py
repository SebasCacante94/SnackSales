"""Tests for the pricing domain services."""

import uuid
from decimal import Decimal
from typing import Any, cast
from unittest import mock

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
    remove_pricelist_item,
    set_default_pricelist,
    update_pricelist,
    update_pricelist_item,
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
    def test_create_with_empty_string_name_should_raise(self) -> None:
        """``name=""`` must be rejected and must not persist a list."""
        with pytest.raises(PriceListNameRequiredError):
            create_pricelist(name="")
        assert PriceList.objects.count() == 1

    @pytest.mark.django_db
    def test_create_with_single_space_name_should_raise(self) -> None:
        """``name=" "`` must be rejected like an empty name."""
        with pytest.raises(PriceListNameRequiredError):
            create_pricelist(name=" ")
        assert PriceList.objects.count() == 1

    @pytest.mark.django_db
    def test_create_invalid_name_should_not_persist_any_new_list(self) -> None:
        """An invalid name must never leave any of its attempted rows behind."""
        for name in ("", " ", "   "):
            with pytest.raises(PriceListNameRequiredError):
                create_pricelist(name=name)
        assert PriceList.objects.count() == 1

    @pytest.mark.django_db
    def test_create_without_code_should_default_to_empty(self) -> None:
        """An absent code is stored as an empty string."""
        price_list = create_pricelist(name="Lista A")
        price_list.refresh_from_db()
        assert price_list.code == ""

    @pytest.mark.django_db
    def test_create_with_freeform_code_should_be_accepted(self) -> None:
        """Free-form codes are accepted; no format rule exists (FR-026 pending)."""
        for code in ("ABC-123", "001-A"):
            price_list = create_pricelist(name=f"Lista {code}", code=code)
            price_list.refresh_from_db()
            assert price_list.code == code

    @pytest.mark.django_db
    def test_create_should_generate_uuid7_pk(self) -> None:
        """The created list must have a UUIDv7 primary key (FR-026)."""
        price_list = create_pricelist(name="Lista A")
        assert isinstance(price_list.pk, uuid.UUID)
        assert price_list.pk.version == 7

    @pytest.mark.django_db
    def test_create_should_set_created_at_automatically(self) -> None:
        """created_at must be populated automatically on creation."""
        price_list = create_pricelist(name="Lista A")
        assert price_list.created_at is not None

    @pytest.mark.django_db
    def test_create_normal_list_should_keep_exactly_one_default(self) -> None:
        """Creating a normal list must leave exactly one default (the seed)."""
        create_pricelist(name="Lista A")
        create_pricelist(name="Lista B")
        assert PriceList.objects.filter(is_default=True).count() == 1
        assert PriceList.objects.get(is_default=True).name == DEFAULT_PRICELIST_NAME

    @pytest.mark.django_db
    def test_create_should_never_make_a_default(self) -> None:
        """Creating a list can never produce the default (FR-014, US 22).

        The default exists only via the bootstrap migration and can change
        only through ``set_default_pricelist``; ``create_pricelist`` has no
        path to mark a list as default.
        """
        created = create_pricelist(name="Lista General")
        created.refresh_from_db()
        assert created.is_default is False
        assert PriceList.objects.filter(is_default=True).count() == 1
        assert PriceList.objects.get(is_default=True).name == DEFAULT_PRICELIST_NAME

    @pytest.mark.django_db
    def test_create_with_instance_should_persist_that_same_object(self) -> None:
        """Passing ``instance`` persists that object, keeping its UUIDv7 pk.

        Django Admin relies on this so the form's instance and the persisted
        row are the same object and inline PriceListItems attach to the real
        pk without a manual ``obj.pk`` copy.
        """
        prebuilt = PriceList(name="Lista Al por Mayor")
        created = create_pricelist(instance=prebuilt, name="Lista Al por Mayor")
        assert created.pk == prebuilt.pk
        assert PriceList.objects.filter(
            pk=prebuilt.pk, name="Lista Al por Mayor"
        ).exists()
        assert created.is_active is True
        assert created.is_default is False

    @pytest.mark.django_db
    def test_create_with_instance_should_normalise_fields(self) -> None:
        """The instance is normalised (trimmed name/code, forced non-default)
        regardless of any values it carried before creation."""
        prebuilt = PriceList(name=" bruto ", code=" X ", is_default=True)
        created = create_pricelist(instance=prebuilt, name=" bruto ", code=" X ")
        created.refresh_from_db()
        assert created.name == "bruto"
        assert created.code == "X"
        assert created.is_default is False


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

    @pytest.mark.django_db
    def test_promote_should_preserve_uuids_and_other_fields(self) -> None:
        """A promotion must only flip is_default; every other field is untouched."""
        previous = self._current_default()
        promoted = create_pricelist(name="Lista A", code="A")
        previous_uuid = previous.pk
        promoted_uuid = promoted.pk
        previous_created = previous.created_at
        promoted_created = promoted.created_at
        set_default_pricelist(promoted)
        previous.refresh_from_db()
        promoted.refresh_from_db()
        assert promoted.pk == promoted_uuid
        assert previous.pk == previous_uuid
        assert promoted.created_at == promoted_created
        assert previous.created_at == previous_created
        assert promoted.name == "Lista A"
        assert promoted.code == "A"
        assert previous.name == DEFAULT_PRICELIST_NAME
        assert previous.code == ""
        assert promoted.is_default is True
        assert previous.is_default is False

    @pytest.mark.django_db
    def test_promote_when_race_trips_index_should_translate_integrity_error(
        self,
    ) -> None:
        """A concurrent promotion that trips the partial index surfaces as a
        domain error.

        The unique-index backstop is exercised deterministically by simulating
        the race state: the patched ``update`` no-op keeps the previous default
        in place, so saving the promoted list as default trips the partial
        unique index. The service must translate the IntegrityError into
        ``DuplicateDefaultPriceListError`` and leave exactly one default.
        """
        default_before = self._current_default()
        promoted = create_pricelist(name="Lista Concurrente")
        with mock.patch.object(PriceList, "objects") as patched_manager:
            patched_filter = patched_manager.filter.return_value
            # The real previous default keeps its flag: the patched ``update``
            # no-op simulates a promotion that lost the race, so saving the
            # promoted list as default trips the partial unique index. The
            # ``first()`` bookkeeping (used only to read the old default's pk
            # for the audit row) still resolves against the real row.
            patched_filter.first.return_value = default_before
            patched_filter.exclude.return_value.update.return_value = None
            with pytest.raises(DuplicateDefaultPriceListError):
                set_default_pricelist(promoted)
        assert PriceList.objects.filter(is_default=True).count() == 1
        assert PriceList.objects.get(is_default=True).pk == default_before.pk
        assert PriceList.objects.get(pk=promoted.pk).is_default is False
        create_pricelist(name="Lista Posterror")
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
        for price in (49, 1, 0, -5):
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
    def test_add_remaining_fractional_values_should_be_rejected(self) -> None:
        """Values from the current COP contract that are never persisted."""
        price_list, product = self._make_list_and_product()
        for price in ("50.99", "1250.50", "50.123", "50.01"):
            with pytest.raises(NonIntegerPriceError):
                add_pricelist_item(price_list, product, price)
        assert PriceListItem.objects.count() == 0
        assert not PriceListItem.objects.filter(price__in=(50, 1250, 1251)).exists()

    @pytest.mark.django_db
    def test_add_non_numeric_empty_and_ambiguous_strings_should_be_rejected(
        self,
    ) -> None:
        """Non-numeric, empty, and ambiguous strings trip NonIntegerPriceError."""
        price_list, product = self._make_list_and_product()
        for price in ("abc", "", ",", "12,5", "1,000", "0x10", "50x"):
            with pytest.raises(NonIntegerPriceError):
                add_pricelist_item(price_list, product, price)
        assert PriceListItem.objects.count() == 0

    @pytest.mark.django_db
    def test_add_representative_whole_prices_should_be_accepted(self) -> None:
        """Representative whole-COP values are all accepted and stored intact."""
        price_list = create_pricelist(name="Lista A")
        for price in (50, 100, 1250, 100000):
            product = Product.objects.create(name=f"Papas {price}")
            item = add_pricelist_item(price_list, product, price)
            assert item.price == price
            assert isinstance(item.price, int)

    @pytest.mark.django_db
    def test_add_should_generate_uuid7_pk(self) -> None:
        """A PriceListItem gets a UUIDv7 primary key (FR-026)."""
        price_list, product = self._make_list_and_product()
        item = add_pricelist_item(price_list, product, 1500)
        assert isinstance(item.pk, uuid.UUID)
        assert item.pk.version == 7

    @pytest.mark.django_db
    def test_add_multiple_products_to_same_list_should_succeed(self) -> None:
        """Different products can be priced together in the same list."""
        price_list = create_pricelist(name="Lista A")
        first = Product.objects.create(name="Papas Limón")
        second = Product.objects.create(name="Papas BBQ")
        add_pricelist_item(price_list, first, 1500)
        add_pricelist_item(price_list, second, 1800)
        assert PriceListItem.objects.filter(price_list=price_list).count() == 2

    @pytest.mark.django_db
    def test_concurrent_duplicate_should_translate_integrity_error(self) -> None:
        """A duplicate that slips past the pre-check still surfaces as a domain error.

        The unique (price_list, product) constraint is the real guarantee under
        concurrency. The pre-check is defeated deterministically so the save
        trips the constraint; the service must translate the IntegrityError into
        ``DuplicatePriceListItemError``, persist nothing, and stay usable.
        """
        price_list, product = self._make_list_and_product()
        add_pricelist_item(price_list, product, 1500)
        with mock.patch.object(PriceListItem, "objects") as patched_manager:
            patched_manager.filter.return_value.exists.return_value = False
            with pytest.raises(DuplicatePriceListItemError):
                add_pricelist_item(price_list, product, 2000)
        assert PriceListItem.objects.filter(price_list=price_list).count() == 1
        other = Product.objects.create(name="Papas BBQ")
        add_pricelist_item(price_list, other, 1500)
        assert PriceListItem.objects.filter(price_list=price_list).count() == 2

    @pytest.mark.django_db
    def test_add_float_price_should_be_rejected(self) -> None:
        """Floats are out of the service contract, regardless of their value."""
        price_list, product = self._make_list_and_product()
        for price in (1250.0, 50.01, 1250.5):
            with pytest.raises(NonIntegerPriceError):
                add_pricelist_item(price_list, product, cast(Any, price))
        assert PriceListItem.objects.count() == 0

    @pytest.mark.django_db
    def test_add_decimal_object_should_be_rejected(self) -> None:
        """A Decimal, even ``Decimal("1250.00")``, is out of the service contract."""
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

    @pytest.mark.django_db
    def test_update_with_empty_code_should_be_valid(self) -> None:
        """Clearing a code to an empty string is allowed (code is optional)."""
        price_list = create_pricelist(name="Lista A", code="A")
        update_pricelist(price_list, name="Lista A", code="")
        price_list.refresh_from_db()
        assert price_list.code == ""

    @pytest.mark.django_db
    def test_update_with_empty_name_should_raise_and_not_persist(self) -> None:
        """``name=""`` is rejected exactly like a whitespace-only name."""
        price_list = create_pricelist(name="Lista A", code="A")
        with pytest.raises(PriceListNameRequiredError):
            update_pricelist(price_list, name="", code="B")
        refreshed = PriceList.objects.get(pk=price_list.pk)
        assert refreshed.name == "Lista A"
        assert refreshed.code == "A"

    @pytest.mark.django_db
    def test_update_of_default_list_should_keep_it_default(self) -> None:
        """Editing the default list's fields must not remove its default flag."""
        default = PriceList.objects.get(is_default=True)
        default_pk = default.pk
        update_pricelist(default, name="Lista Renombrada", code="DEF")
        default.refresh_from_db()
        assert default.pk == default_pk
        assert default.name == "Lista Renombrada"
        assert default.code == "DEF"
        assert default.is_default is True
        assert PriceList.objects.filter(is_default=True).count() == 1
        assert PriceList.objects.get(is_default=True).pk == default_pk


class TestUpdatePriceListItem:
    """Tests for update_pricelist_item."""

    def _make_list_item(self, price: int = 1500) -> tuple[PriceList, PriceListItem]:
        """Create a non-default list plus one item at ``price``."""
        price_list = create_pricelist(name="Lista A")
        product = Product.objects.create(name="Papas Limón")
        return price_list, add_pricelist_item(price_list, product, price)

    @pytest.mark.django_db
    def test_update_price_should_edit_in_place(self) -> None:
        """Changing only the price updates the same row, no new row is created."""
        price_list, item = self._make_list_item()
        result = update_pricelist_item(item, product=item.product, price=1750)
        assert result.pk == item.pk
        assert PriceListItem.objects.filter(price_list=price_list).count() == 1
        refreshed = PriceListItem.objects.get(pk=item.pk)
        assert refreshed.price == 1750
        assert isinstance(refreshed.price, int)

    @pytest.mark.django_db
    def test_update_price_with_integer_string_should_persist(self) -> None:
        """A whole-number string price is normalised to an int, in place."""
        price_list, item = self._make_list_item()
        update_pricelist_item(item, product=item.product, price="1750.00")
        assert PriceListItem.objects.filter(price_list=price_list).count() == 1
        refreshed = PriceListItem.objects.get(pk=item.pk)
        assert refreshed.price == 1750
        assert isinstance(refreshed.price, int)

    @pytest.mark.django_db
    def test_update_price_below_minimum_should_raise_and_not_change(self) -> None:
        """A price below MIN_PRICE is rejected without changing the row."""
        price_list, item = self._make_list_item(1500)
        for price in (49, 1, 0, -5):
            with pytest.raises(PriceBelowMinimumError):
                update_pricelist_item(item, product=item.product, price=price)
        refreshed = PriceListItem.objects.get(pk=item.pk)
        assert refreshed.price == 1500
        assert PriceListItem.objects.filter(price_list=price_list).count() == 1

    @pytest.mark.django_db
    def test_update_fractional_price_should_be_rejected(self) -> None:
        """Fractional prices are rejected, never rounded or truncated."""
        _price_list, item = self._make_list_item(1500)
        for price in ("50.50", "1250.99", "75.5"):
            with pytest.raises(NonIntegerPriceError):
                update_pricelist_item(item, product=item.product, price=price)
        refreshed = PriceListItem.objects.get(pk=item.pk)
        assert refreshed.price == 1500

    @pytest.mark.django_db
    def test_update_float_and_decimal_should_be_rejected(self) -> None:
        """Float and Decimal prices are out of the service contract on update."""
        _price_list, item = self._make_list_item(1500)
        # Deliberately pass out-of-contract types (float, Decimal) to prove
        # they are rejected; ``Any`` silences the intentional type mismatch.
        for price in (1250.0, cast(Any, Decimal("1250.00"))):
            with pytest.raises(NonIntegerPriceError):
                update_pricelist_item(item, product=item.product, price=price)
        assert PriceListItem.objects.get(pk=item.pk).price == 1500

    @pytest.mark.django_db
    def test_update_product_should_replace_row_keeping_entry(self) -> None:
        """Switching the product keeps exactly one item in the list."""
        price_list, item = self._make_list_item()
        other = Product.objects.create(name="Papas BBQ")
        result = update_pricelist_item(item, product=other, price=1800)
        assert result.product_id == other.pk
        assert PriceListItem.objects.filter(price_list=price_list).count() == 1
        assert not PriceListItem.objects.filter(
            pk=item.pk, product=item.product
        ).exists()

    @pytest.mark.django_db
    def test_update_to_product_already_in_list_should_raise(self) -> None:
        """Switching to a product already priced in the same list is rejected."""
        price_list, item = self._make_list_item()
        other = Product.objects.create(name="Papas BBQ")
        add_pricelist_item(price_list, other, 1600)
        with pytest.raises(DuplicatePriceListItemError):
            update_pricelist_item(item, product=other, price=1800)
        # The original item is untouched.
        assert PriceListItem.objects.get(pk=item.pk).product_id == item.product_id

    @pytest.mark.django_db
    def test_update_changing_only_price_keeps_product(self) -> None:
        """Editing only the price must not disturb the product association."""
        _price_list, item = self._make_list_item()
        original_product = item.product
        update_pricelist_item(item, product=original_product, price=1750)
        refreshed = PriceListItem.objects.get(pk=item.pk)
        assert refreshed.product_id == original_product.pk
        assert refreshed.price == 1750

    @pytest.mark.django_db
    def test_update_should_preserve_uuid7_pk(self) -> None:
        """Updating the price keeps the same UUIDv7 primary key."""
        _price_list, item = self._make_list_item()
        original_pk = item.pk
        result = update_pricelist_item(item, product=item.product, price=1750)
        assert result.pk == original_pk
        assert isinstance(original_pk, uuid.UUID)
        assert original_pk.version == 7


class TestRemovePriceListItem:
    """Tests for remove_pricelist_item."""

    @pytest.mark.django_db
    def test_remove_should_delete_item(self) -> None:
        """Removing an item deletes it from its PriceList."""
        price_list, item = self._make_list_item()
        remove_pricelist_item(item)
        assert not PriceListItem.objects.filter(pk=item.pk).exists()
        assert PriceListItem.objects.filter(price_list=price_list).count() == 0

    def _make_list_item(self) -> tuple[PriceList, PriceListItem]:
        """Create a non-default list plus one item."""
        price_list = create_pricelist(name="Lista A")
        product = Product.objects.create(name="Papas Limón")
        return price_list, add_pricelist_item(price_list, product, 1500)

    @pytest.mark.django_db
    def test_remove_one_should_leave_others_intact(self) -> None:
        """Removing a single item leaves the other entries of the list present."""
        price_list, item = self._make_list_item()
        product_b = Product.objects.create(name="Papas BBQ")
        add_pricelist_item(price_list, product_b, 1600)
        remove_pricelist_item(item)
        assert not PriceListItem.objects.filter(pk=item.pk).exists()
        assert PriceListItem.objects.filter(price_list=price_list).count() == 1
        assert (
            PriceListItem.objects.get(price_list=price_list).product_id == product_b.pk
        )

    @pytest.mark.django_db
    def test_remove_does_not_touch_price_list_or_other_lists(self) -> None:
        """Removing a row never deletes its PriceList nor items of other lists."""
        price_list_a, item = self._make_list_item()
        price_list_b = create_pricelist(name="Lista B")
        product_b = Product.objects.create(name="Papas BBQ")
        add_pricelist_item(price_list_b, product_b, 1600)
        remove_pricelist_item(item)
        assert PriceList.objects.filter(pk=price_list_a.pk).exists()
        assert PriceListItem.objects.filter(price_list=price_list_b).count() == 1
