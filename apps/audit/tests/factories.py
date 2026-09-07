"""Factories for the audit app."""

from uuid import UUID

import factory
from factory.django import DjangoModelFactory

from apps.audit.models import AuditLog


class AuditLogFactory(DjangoModelFactory):
    """Factory for creating AuditLog instances.

    Defaults to a field-level PRICE_CHANGED record with no actor. Tests
    that need a specific user pass it explicitly at the call site.
    """

    class Meta:
        model = AuditLog

    action = AuditLog.Action.PRICE_CHANGED
    entity_type = "products.product"
    entity_id = factory.LazyFunction(
        lambda: UUID("123e4567-e89b-12d3-a456-426614174000")
    )
    field = "price"
    old_value = "1000"
    new_value = "1500"
