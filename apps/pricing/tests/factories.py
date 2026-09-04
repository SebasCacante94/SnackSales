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
