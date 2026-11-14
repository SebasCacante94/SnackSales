"""The Administrator sale detail's link language and message lifecycle (UIX-072).

Two low-severity inconsistencies reported on ``/ventas/<uuid>/``:

* the back link rendered as passive gray text while the rest of the sales
  module - the list's "Ver" and the modify screen's way back - uses the
  interactive blue; and
* the "La venta fue modificada." success banner was the shell's historical
  static block, with no close control and no fade, instead of the shared
  message component's transient variant the receipt already uses.

The same ticket consolidates the palette: the list's "Ver", the detail's back
link and its clickable receipt number are one visual family. These tests pin
those decisions through the rendered screens (the markup is the contract; no
browser is involved), and drive the real modification POST so the banner is
observed where the Administrator actually sees it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import cast

import pytest
from django.http import HttpResponseBase
from django.test import Client as HttpClient
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import AdministratorFactory, VendorFactory
from apps.sales.models import Sale
from apps.sales.tests.sale_setup import modify_payload, registered_sale_for
from apps.sales.views import SALE_MODIFIED_MESSAGE
from tests.markup import anchor_with_attribute
from tests.sessions import screen_markup, signed_in_as

pytestmark = pytest.mark.django_db

#: The interactive tokens every action link in the sales module shares.
INTERACTIVE_LINK_TOKENS = (
    "text-blue-600",
    "hover:text-blue-800",
    "hover:underline",
)

#: The check icon the shared component uses for a success message. Pinned as a
#: path fragment rather than the whole SVG so the icon's class can change
#: without weakening what this asserts: a success is announced as a success.
SUCCESS_ICON_PATH = "M9 12.75 11.25 15 15 9.75"


@dataclass
class AdminSale:
    """An Administrator signed in over one Sale owned by a Vendor."""

    user: User
    http: HttpClient
    sale: Sale

    @property
    def detail_url(self) -> str:
        """Return the Administrator detail URL of the Sale."""
        return reverse("sales:admin_sale_detail", args=[self.sale.pk])


def _admin_sale() -> AdminSale:
    """Build the minimal world the three polished surfaces share."""
    admin = cast(User, AdministratorFactory())
    sale = registered_sale_for(cast(User, VendorFactory()))
    return AdminSale(user=admin, http=signed_in_as(admin), sale=sale)


def _assert_interactive_blue(anchor: str) -> None:
    """Assert one anchor carries the module's interactive blue language."""
    for token in INTERACTIVE_LINK_TOKENS:
        assert token in anchor, f"{token!r} missing from {anchor}"


def _receipt_number_link(body: str, sale: Sale) -> str:
    """Return the anchor whose visible text is the receipt number.

    The header already renders an "Imprimir comprobante" anchor with the same
    ``href``, so ``anchor_with_attribute`` would return the wrong control. The
    number itself is what this ticket makes clickable.
    """
    receipt_url = reverse("sales:admin_sale_receipt", args=[sale.pk])
    for match in re.finditer(r"<a\b[^>]*>.*?</a>", body, re.DOTALL):
        anchor = match.group(0)
        if f'href="{receipt_url}"' in anchor and sale.receipt.number in anchor:
            return anchor
    raise AssertionError("the receipt number is not a link to the receipt")


class TestSalesActionLinks:
    """The list, the way back and the receipt number speak one visual language."""

    def test_back_link_when_rendered_should_use_the_interactive_blue(self) -> None:
        """The detail's way back is a control, not passive secondary text."""
        scenario = _admin_sale()

        body = screen_markup(scenario.http.get(scenario.detail_url))
        back = anchor_with_attribute(
            body, f'href="{reverse("sales:admin_sales_list")}"'
        )

        _assert_interactive_blue(back)
        assert "text-gray-600" not in back

    def test_receipt_number_when_rendered_should_link_to_the_receipt(self) -> None:
        """The number stays the document's identity and a real way to it."""
        scenario = _admin_sale()

        body = screen_markup(scenario.http.get(scenario.detail_url))
        link = _receipt_number_link(body, scenario.sale)

        _assert_interactive_blue(link)
        assert 'target="_blank"' in link
        assert 'rel="noopener"' in link
        assert 'hx-boost="false"' in link

    def test_view_action_when_rendered_should_use_the_interactive_blue(self) -> None:
        """The list's row action shares the detail's palette."""
        scenario = _admin_sale()

        body = screen_markup(scenario.http.get(reverse("sales:admin_sales_list")))
        view_link = anchor_with_attribute(body, f'href="{scenario.detail_url}"')

        assert ">Ver</a>" in view_link
        _assert_interactive_blue(view_link)


class TestModificationFeedback:
    """The edit confirmation is a transient use of the shared message component."""

    def _post_modification(self, scenario: AdminSale) -> HttpResponseBase:
        """Change the only line through the real Administrator modify route."""
        item = scenario.sale.items.get()
        return scenario.http.post(
            reverse("sales:admin_modify", args=[scenario.sale.pk]),
            modify_payload(scenario.sale, **{f"item_qty_{item.pk}": "3"}),
            follow=True,
        )

    def test_modified_sale_when_rendered_should_use_the_transient_banner(
        self,
    ) -> None:
        """Success is closable and fades, pauseable on hover and focus."""
        scenario = _admin_sale()

        response = self._post_modification(scenario)
        body = screen_markup(response)

        assert response.redirect_chain[-1][0] == scenario.detail_url
        assert body.count(SALE_MODIFIED_MESSAGE) == 1
        assert "data-messages" in body
        assert 'data-auto-dismiss="4000"' in body
        assert 'aria-label="Cerrar aviso"' in body
        assert 'role="status"' in body
        assert '@mouseenter="stop()"' in body
        assert '@focusin="stop()"' in body
        assert SUCCESS_ICON_PATH in body

    def test_modified_sale_when_get_again_should_not_repeat_the_banner(self) -> None:
        """The acknowledgement belongs to the redirect, not to the Sale."""
        scenario = _admin_sale()

        self._post_modification(scenario)
        body = screen_markup(scenario.http.get(scenario.detail_url))

        assert SALE_MODIFIED_MESSAGE not in body
