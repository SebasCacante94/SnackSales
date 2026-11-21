"""UIX-115: every business <select> shares one chevron rail.

The native select arrow is painted against the control's right border and
padding does not move it, so the filter selects on the administrative lists
read as cramped. The Application Shell now renders one appearance-none select
with the same SVG chevron 12 px from the right edge and enough right padding
for the text. Because the rule is scoped to ``#main-content``, it covers the
selects written by hand in the filter forms and the ones Django renders from
form widgets without each template repeating a utility.
"""

from __future__ import annotations

import re
from typing import cast

import pytest
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import AdministratorFactory, VendorFactory
from apps.customers.tests.factories import ClientFactory
from apps.products.tests.factories import ProductFactory
from tests.markup import page_body, page_head
from tests.sessions import signed_in_as

pytestmark = pytest.mark.django_db


def _head_and_body(url_name: str) -> tuple[str, str]:
    """Return the shell head and page body for one populated list screen."""
    # The list filters only render when the catalog is non-empty; one row per
    # catalog is enough for the select assertions and keeps the setup shared.
    ProductFactory()
    ClientFactory()
    VendorFactory()
    admin = cast(User, AdministratorFactory())
    markup = signed_in_as(admin).get(reverse(url_name)).content.decode()
    return page_head(markup), page_body(markup)


class TestSharedSelectRail:
    """The shell owns the arrow; a screen never re-declares it."""

    def test_shell_when_rendered_should_define_the_select_rail(self) -> None:
        """The rule removes the native arrow and paints the spaced chevron."""
        head, _ = _head_and_body("products:admin_list")

        assert "#main-content select {" in head
        assert "appearance: none;" in head
        assert 'background-image: url("data:image/svg+xml' in head
        assert "background-position: right 0.75rem center;" in head
        assert "padding-right: 2.5rem;" in head

    @pytest.mark.parametrize(
        ("url_name", "select_names"),
        [
            ("products:admin_list", ("status", "sort", "direction")),
            ("pricing:admin_list", ("status",)),
            ("customers:admin_list", ("status", "price_list")),
            ("accounts:users_list", ("status",)),
            ("sales:admin_sales_list", ("status", "client", "vendor")),
        ],
    )
    def test_named_filter_when_rendered_should_render_a_select(
        self, url_name: str, select_names: tuple[str, ...]
    ) -> None:
        """The screens named by the report still route their filters through one."""
        _, body = _head_and_body(url_name)

        for name in select_names:
            assert re.search(
                rf'<select\b[^>]*\bname="{re.escape(name)}"',
                body,
            ), f"{url_name} renders no select named {name!r}"
