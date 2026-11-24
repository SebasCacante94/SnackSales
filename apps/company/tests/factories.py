"""Factories for the company identity app.

Only ``CompanyLogoVersion`` gets a factory: the ``CompanyLogo`` singleton is
created by the ``company.0002`` data migration, so a factory for it would
collide with the row every real deployment already has. Tests read the
singleton and update its fields through the service under test.
"""

from __future__ import annotations

import uuid

import factory
from django.utils import timezone
from factory.django import DjangoModelFactory

from apps.company.models import CompanyLogoVersion


class CompanyLogoVersionFactory(DjangoModelFactory):
    """A stored-version metadata row with each name in its own token folder."""

    class Meta:
        model = CompanyLogoVersion

    version = factory.Sequence(lambda n: n + 1)
    token = factory.Sequence(lambda n: uuid.UUID(int=n + 1))
    master_name = factory.LazyAttribute(
        lambda version: f"company/logo/{version.token}/master.png"
    )
    display_name = factory.LazyAttribute(
        lambda version: f"company/logo/{version.token}/display.png"
    )
    small_name = factory.LazyAttribute(
        lambda version: f"company/logo/{version.token}/small.png"
    )
    site_icon_32_name = factory.LazyAttribute(
        lambda version: f"company/logo/{version.token}/site_icon_32.png"
    )
    site_icon_ico_name = factory.LazyAttribute(
        lambda version: f"company/logo/{version.token}/site_icon.ico"
    )
    apple_touch_icon_name = factory.LazyAttribute(
        lambda version: f"company/logo/{version.token}/apple_touch_icon.png"
    )
    created_at = factory.LazyFunction(timezone.now)
