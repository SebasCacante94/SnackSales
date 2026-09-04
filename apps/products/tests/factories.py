"""Factories for the products app."""

import factory
from factory.django import DjangoModelFactory

from apps.products.models import Product


class ProductFactory(DjangoModelFactory):
    """Factory for creating Product instances."""

    class Meta:
        model = Product

    name = factory.Sequence(lambda n: f"Papas {n}")
    code = ""
    description = ""
    is_active = True
    photo = ""
