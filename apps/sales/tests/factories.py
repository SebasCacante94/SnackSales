"""Factories for the sales app.

Note: The canonical way to create a Sale in production code is through the
``register_sale`` service, which atomically creates the Sale, its SaleItems,
and the Receipt with a sequential number, and freezes the identifying data the
Receipt displays (ADR 0010). These factories create the model instances
directly for unit tests that don't need the full business logic. For
integration tests, prefer using ``register_sale`` directly.

Money is whole COP (``int``), never ``Decimal`` or ``float``. The frozen
snapshot fields are derived from the related objects so a factory-made Sale is
as faithful as a registered one; ``register_sale`` captures the same values in
its own transaction.
"""

import factory
from django.utils import timezone
from factory.django import DjangoModelFactory

from apps.accounts.tests.factories import UserFactory
from apps.customers.tests.factories import ClientFactory
from apps.products.tests.factories import ProductFactory
from apps.sales.models import (
    CONFIRMATION_ATTEMPT_LEASE,
    Receipt,
    ReceiptSequence,
    Sale,
    SaleConfirmationAttempt,
    SaleItem,
)


class SaleFactory(DjangoModelFactory):
    """Factory for creating Sale instances.

    Note: This creates a Sale directly without going through register_sale.
    For tests that need the full atomic creation (Sale + SaleItems + Receipt),
    use the ``register_sale`` service instead.

    The frozen client/vendor fields are derived from the related objects,
    mirroring what ``register_sale`` captures, so tests that render the
    Receipt see a realistic document.
    """

    class Meta:
        model = Sale

    client = factory.SubFactory(ClientFactory)
    vendor = factory.SubFactory(UserFactory)
    status = Sale.Status.ACTIVE
    total = 0
    payment_method = Sale.PaymentMethod.CASH
    version = 1

    client_business_name = factory.LazyAttribute(lambda o: o.client.business_name)
    client_full_name = factory.LazyAttribute(lambda o: o.client.full_name)
    client_nit = factory.LazyAttribute(lambda o: o.client.nit)
    client_address = factory.LazyAttribute(lambda o: o.client.address)
    client_department = factory.LazyAttribute(lambda o: o.client.department)
    client_municipality = factory.LazyAttribute(lambda o: o.client.municipality)
    client_phone = factory.LazyAttribute(lambda o: o.client.phone)
    vendor_full_name = factory.LazyAttribute(lambda o: o.vendor.get_full_name())

    @classmethod
    def _create(cls, model_class, *args, **kwargs):
        """Place the Sale at an explicit ``created_at`` when one is given.

        ``Sale.created_at`` is ``auto_now_add``, so Django overwrites whatever
        the constructor receives at insert time and the caller's instant would
        silently become "now". Placement inside a window is the subject of
        whole test classes (dashboard periods, date filters), so the factory
        honours the instant here rather than leaving every test to write it
        back with an ``update()`` afterwards.

        Pass an aware datetime - ``tests.dates.local_instant`` builds one from
        a business-local date - and the row lands exactly there, in memory as
        well as in the database. Omitting ``created_at`` behaves exactly as
        before: ``auto_now_add`` stamps it. The explicit instant costs one
        extra UPDATE, so tests that do not care about placement should keep
        omitting it.
        """
        created_at = kwargs.pop("created_at", None)
        sale = super()._create(model_class, *args, **kwargs)
        if created_at is not None:
            Sale.objects.filter(pk=sale.pk).update(created_at=created_at)
            sale.created_at = created_at
        return sale


class SaleItemFactory(DjangoModelFactory):
    """Factory for creating SaleItem instances.

    ``subtotal`` is derived from ``quantity * unit_price`` so the factory
    never produces an internally inconsistent line, and the frozen product
    fields mirror what the line captured at creation (ADR 0010).
    """

    class Meta:
        model = SaleItem

    sale = factory.SubFactory(SaleFactory)
    product = factory.SubFactory(ProductFactory)
    quantity = 1
    unit_price = 1500
    subtotal = factory.LazyAttribute(lambda o: o.unit_price * o.quantity)
    product_name = factory.LazyAttribute(lambda o: o.product.name)
    product_code = factory.LazyAttribute(lambda o: o.product.code)


class ReceiptFactory(DjangoModelFactory):
    """Factory for creating Receipt instances."""

    class Meta:
        model = Receipt

    sale = factory.SubFactory(SaleFactory)
    number = factory.Sequence(lambda n: f"2026-{n:05d}")


class ReceiptSequenceFactory(DjangoModelFactory):
    """Factory for creating ReceiptSequence instances."""

    class Meta:
        model = ReceiptSequence

    year = factory.Sequence(lambda n: 2024 + n)
    last_number = 0


class SaleConfirmationAttemptFactory(DjangoModelFactory):
    """Factory for creating a pending confirmation attempt.

    The defaults describe a live claim that satisfies every row-level check:
    one timestamp for creation and claim, and a five-minute lease. Tests that
    need a terminal state override ``status`` together with ``sale`` and
    ``resolved_at`` as required - the database rejects an impossible
    combination, which is the point of the constraints.
    """

    class Meta:
        model = SaleConfirmationAttempt

    actor = factory.SubFactory(UserFactory)
    idempotency_key = factory.Sequence(lambda n: f"attempt-{n:08d}")
    status = SaleConfirmationAttempt.Status.PENDING
    created_at = factory.LazyFunction(timezone.now)
    claimed_at = factory.LazyAttribute(lambda o: o.created_at)
    lease_expires_at = factory.LazyAttribute(
        lambda o: o.claimed_at + CONFIRMATION_ATTEMPT_LEASE
    )
