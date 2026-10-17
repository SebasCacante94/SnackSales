"""Factories for the pricing app."""

import factory
from factory.django import DjangoModelFactory

from apps.pricing.models import PriceList, PriceListItem
from apps.products.tests.factories import ProductFactory


class PriceListFactory(DjangoModelFactory):
    """Factory for creating PriceList instances."""

    class Meta:
        model = PriceList

    name = factory.Sequence(lambda n: f"Lista {n}")
    code = ""
    is_default = False
    is_active = True


class PriceListItemFactory(DjangoModelFactory):
    """Factory for creating PriceListItem instances."""

    class Meta:
        model = PriceListItem

    price_list = factory.SubFactory(PriceListFactory)
    product = factory.SubFactory(ProductFactory)
    price = factory.Sequence(lambda n: 1000 + n * 100)


def default_price_list() -> PriceList:
    """Return the default PriceList seeded by the bootstrap migration.

    Test setup needs the single fallback list the system already ships with
    rather than a new one: a second active list would consume a slot of the
    5-active quota and change what price resolution falls back to. Lives here
    because it is pricing test setup for a pricing model - test modules ask
    for it instead of redeclaring the query.
    """
    return PriceList.objects.get(is_active=True, is_default=True)
