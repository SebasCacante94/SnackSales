"""Factories for the customers app."""

import factory
from factory.django import DjangoModelFactory

from apps.customers.models import Client
from apps.pricing.tests.factories import PriceListFactory


class ClientFactory(DjangoModelFactory):
    """Factory for creating Client instances."""

    class Meta:
        model = Client

    business_name = factory.Sequence(lambda n: f"Tienda {n}")
    first_name = factory.Sequence(lambda n: f"Juan{n}")
    second_name = ""
    first_last_name = factory.Sequence(lambda n: f"Perez{n}")
    second_last_name = ""
    code = ""
    phone = ""
    address = ""
    municipality = ""
    department = ""
    contact_info = ""
    nit = ""
    is_active = True
    price_list = factory.SubFactory(PriceListFactory)
