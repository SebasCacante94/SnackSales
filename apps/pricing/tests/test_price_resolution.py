"""Tests for the price resolution service (ticket 06).

``resolve_price`` determines the price a Product carries for a Client at
the moment of a Sale: the Client's assigned PriceList first, the default
PriceList as fallback, and ``UnresolvablePriceError`` when neither has it.
"""

from unittest import mock

import pytest

from apps.customers.models import Client
from apps.customers.services import create_client
from apps.pricing.exceptions import UnresolvablePriceError
from apps.pricing.models import PriceList, PriceListItem
from apps.pricing.services import (
    add_pricelist_item,
    create_pricelist,
    resolve_price,
)
from apps.products.models import Product


def _make_product(name: str = "Papas Limón") -> Product:
    """Create and return a persisted product."""
    return Product.objects.create(name=name)


def _make_client(price_list: PriceList) -> Client:
    """Create and return a persisted client assigned to ``price_list``."""
    return create_client(
        business_name="Tienda Test",
        first_name="Juan",
        first_last_name="Pérez",
        price_list=price_list,
    )


def _default_pricelist() -> PriceList:
    """Return the single default PriceList seeded by the bootstrap migration."""
    return PriceList.objects.get(is_default=True)


@pytest.mark.django_db
class TestResolvePrice:
    """Tests for resolve_price."""

    def test_resolve_when_in_client_list_should_use_client_price(self) -> None:
        """The Client's assigned list wins over the default when both have it."""
        product = _make_product()
        client_list = create_pricelist(name="Lista del Cliente")
        default_list = _default_pricelist()
        add_pricelist_item(client_list, product, 1500)
        add_pricelist_item(default_list, product, 2000)
        client = _make_client(client_list)

        price = resolve_price(client, product)

        assert price == 1500
        assert isinstance(price, int)

    def test_resolve_when_missing_in_client_list_should_use_default(self) -> None:
        """A Product absent from the Client's list falls back to the default."""
        product = _make_product()
        client_list = create_pricelist(name="Lista del Cliente")
        add_pricelist_item(_default_pricelist(), product, 2000)
        client = _make_client(client_list)

        price = resolve_price(client, product)

        assert price == 2000
        assert isinstance(price, int)

    def test_resolve_when_client_in_default_list_should_use_default_price(
        self,
    ) -> None:
        """A Client assigned to the default list resolves directly from it."""
        product = _make_product()
        add_pricelist_item(_default_pricelist(), product, 1750)
        client = _make_client(_default_pricelist())

        price = resolve_price(client, product)

        assert price == 1750

    def test_resolve_when_missing_in_both_lists_should_raise(self) -> None:
        """No price in the Client's list or the default raises the domain error."""
        product = _make_product()
        client_list = create_pricelist(name="Lista del Cliente")
        add_pricelist_item(client_list, _make_product("Papas BBQ"), 1600)
        assert not PriceListItem.objects.filter(product=product).exists()
        client = _make_client(client_list)

        with pytest.raises(UnresolvablePriceError) as exc_info:
            resolve_price(client, product)

        assert exc_info.value.product_name == "Papas Limón"
        assert exc_info.value.client_name == "Tienda Test"

    def test_resolve_when_no_default_list_should_raise(self) -> None:
        """With no default list and no price in the Client's list, raise.

        The edge case per ticket 06: the Client's assigned list lacks the
        product and there is no default list to fall back to, so the price
        is unresolvable.
        """
        product = _make_product()
        client_list = create_pricelist(name="Lista del Cliente")
        client = _make_client(client_list)

        with mock.patch.object(PriceList, "objects") as patched_manager:
            patched_manager.filter.return_value.first.return_value = None
            with pytest.raises(UnresolvablePriceError) as exc_info:
                resolve_price(client, product)

        assert exc_info.value.product_name == "Papas Limón"
        assert exc_info.value.client_name == "Tienda Test"

    def test_resolve_differs_between_lists_for_same_product(self) -> None:
        """Each Client resolves the same Product at their own list's price."""
        product = _make_product()
        list_a = create_pricelist(name="Lista A")
        list_b = create_pricelist(name="Lista B")
        add_pricelist_item(list_a, product, 1200)
        add_pricelist_item(list_b, product, 1300)
        client_a = _make_client(list_a)
        client_b = _make_client(list_b)

        assert resolve_price(client_a, product) == 1200
        assert resolve_price(client_b, product) == 1300
