"""Tests for the price resolution service (ticket 06).

``resolve_price`` determines the price a Product carries for a Client at
the moment of a Sale: the Client's assigned PriceList first, the default
PriceList as fallback, and ``UnresolvablePriceError`` when neither has it.
"""

from unittest import mock

import pytest

from apps.customers.models import Client
from apps.customers.tests.factories import ClientFactory
from apps.pricing.exceptions import UnresolvablePriceError
from apps.pricing.models import PriceList, PriceListItem
from apps.pricing.services import (
    add_pricelist_item,
    create_pricelist,
    is_product_available_for_client,
    listing_for_client,
    resolve_price,
)
from apps.products.models import Product
from apps.products.tests.factories import ProductFactory


def _default_pricelist() -> PriceList:
    """Return the single default PriceList seeded by the bootstrap migration."""
    return PriceList.objects.get(is_default=True)


@pytest.mark.django_db
class TestResolvePrice:
    """Tests for resolve_price."""

    def test_resolve_when_in_client_list_should_use_client_price(self) -> None:
        """The Client's assigned list wins over the default when both have it."""
        product = ProductFactory()
        client_list = create_pricelist(name="Lista del Cliente")
        default_list = _default_pricelist()
        add_pricelist_item(client_list, product, 1500)
        add_pricelist_item(default_list, product, 2000)
        client = ClientFactory(price_list=client_list)

        price = resolve_price(client, product)

        assert price == 1500
        assert isinstance(price, int)

    def test_resolve_when_missing_in_client_list_should_use_default(self) -> None:
        """A Product absent from the Client's list falls back to the default."""
        product = ProductFactory()
        client_list = create_pricelist(name="Lista del Cliente")
        add_pricelist_item(_default_pricelist(), product, 2000)
        client = ClientFactory(price_list=client_list)

        price = resolve_price(client, product)

        assert price == 2000
        assert isinstance(price, int)

    def test_resolve_when_client_in_default_list_should_use_default_price(
        self,
    ) -> None:
        """A Client assigned to the default list resolves directly from it."""
        product = ProductFactory()
        add_pricelist_item(_default_pricelist(), product, 1750)
        client = ClientFactory(price_list=_default_pricelist())

        price = resolve_price(client, product)

        assert price == 1750

    def test_resolve_when_missing_in_both_lists_should_raise(self) -> None:
        """No price in the Client's list or the default raises the domain error."""
        product = ProductFactory()
        client_list = create_pricelist(name="Lista del Cliente")
        add_pricelist_item(client_list, ProductFactory(name="Papas BBQ"), 1600)
        assert not PriceListItem.objects.filter(product=product).exists()
        client = ClientFactory(price_list=client_list)

        with pytest.raises(UnresolvablePriceError) as exc_info:
            resolve_price(client, product)

        assert exc_info.value.product_name == product.name
        assert exc_info.value.client_name == client.display_name

    def test_resolve_when_no_default_list_should_raise(self) -> None:
        """With no default list and no price in the Client's list, raise.

        The edge case per ticket 06: the Client's assigned list lacks the
        product and there is no default list to fall back to, so the price
        is unresolvable.
        """
        product = ProductFactory()
        client_list = create_pricelist(name="Lista del Cliente")
        client = ClientFactory(price_list=client_list)

        with mock.patch.object(PriceList, "objects") as patched_manager:
            patched_manager.filter.return_value.first.return_value = None
            with pytest.raises(UnresolvablePriceError) as exc_info:
                resolve_price(client, product)

        assert exc_info.value.product_name == product.name
        assert exc_info.value.client_name == client.display_name

    def test_resolve_differs_between_lists_for_same_product(self) -> None:
        """Each Client resolves the same Product at their own list's price."""
        product = ProductFactory()
        list_a = create_pricelist(name="Lista A")
        list_b = create_pricelist(name="Lista B")
        add_pricelist_item(list_a, product, 1200)
        add_pricelist_item(list_b, product, 1300)
        client_a = ClientFactory(price_list=list_a)
        client_b = ClientFactory(price_list=list_b)

        assert resolve_price(client_a, product) == 1200
        assert resolve_price(client_b, product) == 1300


@pytest.mark.django_db
class TestListingForClient:
    """Tests for listing_for_client (availability list for the sale flow)."""

    def _prices(self, client: Client) -> dict[str, Product]:
        """Return a product-id to price mapping from listing_for_client."""
        return {str(c[0].pk): c[1] for c in listing_for_client(client)}

    def test_listing_includes_client_list_and_default_fallback(self) -> None:
        """Products from the Client's list and the default fallback are listed."""
        client = ClientFactory(price_list=_default_pricelist())
        own = ProductFactory(name="Papas Limón")
        add_pricelist_item(client.price_list, own, 1500)
        default_priced = ProductFactory(name="Papas BBQ")
        add_pricelist_item(_default_pricelist(), default_priced, 1750)

        prices = self._prices(client)

        assert prices[str(own.pk)] == 1500
        assert prices[str(default_priced.pk)] == 1750

    def test_listing_client_list_wins_over_default(self) -> None:
        """A Product in both lists is priced at the Client's list price."""
        product = ProductFactory()
        client_list = create_pricelist(name="Lista del Cliente")
        add_pricelist_item(client_list, product, 1500)
        add_pricelist_item(_default_pricelist(), product, 2000)
        client = ClientFactory(price_list=client_list)

        prices = self._prices(client)

        assert prices[str(product.pk)] == 1500

    def test_listing_excludes_products_without_resolvable_price(self) -> None:
        """A Product absent from both lists is not listed (BR-006)."""
        product = ProductFactory(name="Papas Sin Precio")
        client = ClientFactory(price_list=_default_pricelist())

        prices = self._prices(client)

        assert str(product.pk) not in prices

    def test_listing_excludes_inactive_products(self) -> None:
        """Deactivated Products are never offered for sale."""
        inactive = ProductFactory(name="Papas Inactivas", is_active=False)
        add_pricelist_item(_default_pricelist(), inactive, 1500)
        active = ProductFactory(name="Papas Activas")
        add_pricelist_item(_default_pricelist(), active, 1200)
        client = ClientFactory(price_list=_default_pricelist())

        prices = self._prices(client)

        assert str(active.pk) in prices
        assert str(inactive.pk) not in prices

    def test_listing_filters_by_search_substring(self) -> None:
        """A search substring narrows the listed Products by name."""
        client = ClientFactory(price_list=_default_pricelist())
        limon = ProductFactory(name="Papas Limón")
        bbq = ProductFactory(name="Papas BBQ")
        add_pricelist_item(client.price_list, limon, 1500)
        add_pricelist_item(client.price_list, bbq, 1600)

        listed = listing_for_client(client, search="limón")

        assert [c[0].pk for c in listed] == [limon.pk]

    def test_listing_sorts_by_product_name(self) -> None:
        """Listing follows the Product model's default (name) ordering."""
        client = ClientFactory(price_list=_default_pricelist())
        b = ProductFactory(name="Papas BBQ")
        a = ProductFactory(name="Papas Ajo")
        add_pricelist_item(client.price_list, b, 1500)
        add_pricelist_item(client.price_list, a, 1600)

        names = [c[0].name for c in listing_for_client(client)]

        assert names == ["Papas Ajo", "Papas BBQ"]


@pytest.mark.django_db
class TestIsProductAvailableForClient:
    """Tests for is_product_available_for_client (the availability gate used
    by the Vendor sale add-item flow)."""

    def test_available_when_priced_in_client_list(self) -> None:
        """An active Product priced in the Client's list is available."""
        client = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory()
        add_pricelist_item(client.price_list, product, 1500)

        assert is_product_available_for_client(client, product)

    def test_available_when_priced_in_default_fallback(self) -> None:
        """An active Product only in the default list is still available."""
        client = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory()
        add_pricelist_item(_default_pricelist(), product, 1500)

        assert is_product_available_for_client(client, product)

    def test_unavailable_when_not_priced_anywhere(self) -> None:
        """A Product with no resolvable price is unavailable (BR-006 / US 30)."""
        client = ClientFactory(price_list=_default_pricelist())
        product = ProductFactory()

        assert not is_product_available_for_client(client, product)

    def test_unavailable_when_product_inactive(self) -> None:
        """A deactivated Product is never available even if priced."""
        product = ProductFactory(is_active=False)
        add_pricelist_item(_default_pricelist(), product, 1500)
        client = ClientFactory(price_list=_default_pricelist())

        assert not is_product_available_for_client(client, product)
