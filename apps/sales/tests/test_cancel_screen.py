"""The cancellation screen contract (ADR 0021, ticket 03).

The cancellation form is a native full-page form: the shell's HTMX boost must
not intercept its POST, because a rejected reason (400) and a stock contention
(409) have to render as full pages with their messages visible. The
Administrator reaches the same view under ``/ventas/`` with administrative
navigation and the way back to the administrative detail, while the Vendor
keeps ``/mis-ventas/``. Both surfaces state that the whole Sale is cancelled,
that controlled units return to stock and that a later quality problem is a
loss.
"""

from __future__ import annotations

from typing import cast

import pytest
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import AdministratorFactory, VendorFactory
from apps.sales.tests.sale_setup import registered_sale_for
from tests.markup import active_nav_state, form_opening_tag, page_body
from tests.sessions import screen_markup, signed_in_as

pytestmark = pytest.mark.django_db

#: Copy every cancellation surface and its dialog must state. The three facts
#: are the whole-Sale scope, the current-generation stock restitution and the
#: later loss path; none of them may be dropped in a future copy edit.
CANCEL_COPY_FRAGMENTS = ("venta completa", "existencias", "merma")


class TestCancellationScreenSurface:
    """Each route keeps its own shell entry and its own way back."""

    def test_vendor_form_when_rendered_should_be_native_and_stay_on_its_surface(
        self,
    ) -> None:
        """The Vendor posts a plain form and returns to the Vendor detail."""
        vendor = cast(User, VendorFactory())
        sale = registered_sale_for(vendor)
        url = reverse("sales:cancel", args=[sale.pk])

        response = signed_in_as(vendor).get(url)
        content = response.content.decode()
        body = page_body(content)
        form = form_opening_tag(body, url)

        assert response.status_code == 200
        assert 'method="post"' in form
        assert 'hx-boost="false"' in form
        assert "hx-post" not in form
        assert active_nav_state(content)[0] == "sales:my_sales"
        assert f'href="{reverse("sales:detail", args=[sale.pk])}"' in body

    def test_admin_form_when_rendered_should_use_the_admin_surface(self) -> None:
        """The Administrator route highlights Ventas and returns to its detail."""
        admin = cast(User, AdministratorFactory())
        sale = registered_sale_for(cast(User, VendorFactory()))
        url = reverse("sales:admin_cancel", args=[sale.pk])

        response = signed_in_as(admin).get(url)
        content = response.content.decode()
        body = page_body(content)
        form = form_opening_tag(body, url)

        assert response.status_code == 200
        assert url.startswith("/ventas/")
        assert 'hx-boost="false"' in form
        assert active_nav_state(content)[0] == "sales:admin_sales_list"
        assert f'href="{reverse("sales:admin_sale_detail", args=[sale.pk])}"' in body

    def test_admin_form_when_rendered_for_a_foreign_sale_should_be_allowed(
        self,
    ) -> None:
        """An Administrator can open any Sale's cancellation screen."""
        admin = cast(User, AdministratorFactory())
        sale = registered_sale_for(cast(User, VendorFactory()))

        response = signed_in_as(admin).get(
            reverse("sales:admin_cancel", args=[sale.pk])
        )

        assert response.status_code == 200

    def test_admin_form_when_vendor_requests_a_foreign_sale_should_answer_404(
        self,
    ) -> None:
        """The administrative route never widens a Vendor's ownership scope."""
        sale = registered_sale_for(cast(User, VendorFactory()))

        response = signed_in_as(cast(User, VendorFactory())).get(
            reverse("sales:admin_cancel", args=[sale.pk])
        )

        assert response.status_code == 404

    def test_cancel_form_when_rendered_should_state_scope_stock_and_loss(
        self,
    ) -> None:
        """The screen explains what a cancellation does beyond read-only."""
        vendor = cast(User, VendorFactory())
        sale = registered_sale_for(vendor)

        body = screen_markup(
            signed_in_as(vendor).get(reverse("sales:cancel", args=[sale.pk]))
        )

        for fragment in CANCEL_COPY_FRAGMENTS:
            assert fragment in body

    @pytest.mark.parametrize("surface", ["vendor", "admin"])
    def test_cancel_dialog_when_rendered_should_state_scope_stock_and_loss(
        self, surface: str
    ) -> None:
        """The confirmation dialog carries the same three facts as the screen."""
        sale = registered_sale_for(cast(User, VendorFactory()))
        if surface == "admin":
            actor = cast(User, AdministratorFactory())
            detail_name = "sales:admin_sale_detail"
        else:
            actor = sale.vendor
            detail_name = "sales:detail"

        body = screen_markup(
            signed_in_as(actor).get(reverse(detail_name, args=[sale.pk]))
        )

        for fragment in CANCEL_COPY_FRAGMENTS:
            assert fragment in body
