"""Database-free company identity for the error pages (ADR 0022, ticket 06).

The normal identity composes the name, initial and logo. The 400/403/404
handlers cannot pay the singleton read, so they consume the leaf
:mod:`apps.company.static_identity` instead. These tests pin that leaf's
normalization, its zero-query and database-outage behavior, the shared
composition with ``company_identity()``, and its structural independence from
the ORM.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from django.db import DatabaseError
from django.test import override_settings
from django.urls import reverse

from apps.company.identity import company_identity
from apps.company.static_identity import (
    StaticCompanyIdentity,
    static_company_identity,
)

pytestmark = pytest.mark.django_db

COMPANY_NAME = "Snacho's"


class TestStaticCompanyIdentity:
    """The error pages compose the name without touching models or the ORM."""

    def test_when_name_is_configured_should_normalize_and_compose_initial(
        self,
    ) -> None:
        with override_settings(COMPANY_NAME="  Snack   Sales  "):
            identity = static_company_identity()

        assert identity == StaticCompanyIdentity(name="Snack Sales", initial="S")

    def test_when_initial_is_preceded_by_symbols_should_use_the_first_alphanumeric(
        self,
    ) -> None:
        with override_settings(COMPANY_NAME="  ¡Óptica!"):
            identity = static_company_identity()

        assert identity.name == "¡Óptica!"
        assert identity.initial == "Ó"

    def test_when_composed_should_not_query_the_database(
        self, django_assert_num_queries: Any
    ) -> None:
        with (
            override_settings(COMPANY_NAME=COMPANY_NAME),
            django_assert_num_queries(0),
        ):
            identity = static_company_identity()

        assert identity.name == COMPANY_NAME

    def test_when_database_is_unavailable_should_still_compose(self) -> None:
        with (
            override_settings(COMPANY_NAME=COMPANY_NAME),
            patch(
                "django.db.backends.base.base.BaseDatabaseWrapper.cursor",
                side_effect=DatabaseError("database is unavailable"),
            ),
        ):
            identity = static_company_identity()

        assert identity.name == COMPANY_NAME
        assert identity.initial == "S"

    def test_when_normal_identity_is_composed_should_share_the_static_part(
        self,
    ) -> None:
        with override_settings(COMPANY_NAME="  Snack   Sales  "):
            static = static_company_identity()
            composed = company_identity()

        assert (composed.name, composed.initial) == (static.name, static.initial)
        assert (composed.name, composed.initial) == ("Snack Sales", "S")

    def test_when_composed_should_expose_the_stable_site_icon_hrefs(self) -> None:
        with override_settings(COMPANY_NAME=COMPANY_NAME):
            identity = static_company_identity()

        assert identity.site_icon_32_href == reverse(
            "company:site_icon_current",
            args=["32"],
        )
        assert identity.site_icon_ico_href == reverse("company:favicon_ico")
        assert identity.apple_touch_icon_href == reverse(
            "company:site_icon_current",
            args=["apple"],
        )

    def test_when_module_is_read_should_not_import_models_or_the_orm(self) -> None:
        import apps.company.static_identity as module

        source = Path(module.__file__).read_text(encoding="utf-8")

        for forbidden in (
            "from apps.company.models",
            "import apps.company.models",
            "from django.db",
            "import django.db",
        ):
            assert forbidden not in source
