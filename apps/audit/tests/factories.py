"""Factories for the audit app."""

from uuid import UUID

import factory
from factory.django import DjangoModelFactory

from apps.accounts.tests.factories import UserFactory
from apps.audit.models import AuditLog


class AuditLogFactory(DjangoModelFactory):
    """Factory for creating AuditLog instances."""

    class Meta:
        model = AuditLog

    action = AuditLog.Action.PRICE_CHANGED
    entity_type = "products.product"
    entity_id = factory.LazyFunction(
        lambda: UUID("123e4567-e89b-12d3-a456-426614174000")
    )
    user = factory.SubFactory(UserFactory)
    field = "price"
    old_value = "1000"
    new_value = "1500"
    metadata: dict = factory.Dict({})  # type: ignore[assignment]
