"""Factories for the sales app.

Note: The canonical way to create a Sale in production code is through the
``register_sale`` service, which atomically creates the Sale, its SaleItems,
and the Receipt with a sequential number. These factories create the model
instances directly for unit tests that don't need the full business logic.
For integration tests, prefer using ``register_sale`` directly.
"""

from decimal import Decimal

import factory
from factory.django import DjangoModelFactory

from apps.accounts.tests.factories import UserFactory
from apps.customers.tests.factories import ClientFactory
from apps.products.tests.factories import ProductFactory
from apps.sales.models import Receipt, ReceiptSequence, Sale, SaleItem


class SaleFactory(DjangoModelFactory):
    """Factory for creating Sale instances.

    Note: This creates a Sale directly without going through register_sale.
    For tests that need the full atomic creation (Sale + SaleItems + Receipt),
    use the ``register_sale`` service instead.
    """

    class Meta:
        model = Sale

    client = factory.SubFactory(ClientFactory)
    vendor = factory.SubFactory(UserFactory)
    status = Sale.Status.ACTIVE
    total = Decimal("0.00")


class SaleItemFactory(DjangoModelFactory):
    """Factory for creating SaleItem instances."""

    class Meta:
        model = SaleItem

    sale = factory.SubFactory(SaleFactory)
    product = factory.SubFactory(ProductFactory)
    quantity = 1
    unit_price = Decimal("1500.00")
    subtotal = Decimal("1500.00")


class ReceiptFactory(DjangoModelFactory):
    """Factory for creating Receipt instances."""

    class Meta:
        model = Receipt

    sale = factory.SubFactory(SaleFactory)
    number = factory.Sequence(lambda n: f"2026-{n:05d}")
    html_content = "<p>Comprobante de prueba</p>"


class ReceiptSequenceFactory(DjangoModelFactory):
    """Factory for creating ReceiptSequence instances."""

    class Meta:
        model = ReceiptSequence

    year = factory.Sequence(lambda n: 2024 + n)
    last_number = 0
