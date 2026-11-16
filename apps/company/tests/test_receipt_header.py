"""Ticket 05: the shared receipt carries the current company identity.

One document, four ticket surfaces. ``/mis-ventas/<uuid>/comprobante/``,
``/registrar/<uuid>/creada/``, the print-only copy of ``/ventas/<uuid>/`` and
``/ventas/<uuid>/recibo/`` all render ``sales/partials/receipt_body.html``; the
confirmation-result screen reuses the same body.
The header of that shared body is the current company identity - the logo at
24 mm on paper and 56-64 px on screen, the name, the receipt number and the
issue date on the right - never a per-Sale snapshot (ADR 0019).

The document stays readable without a logo: the name alone, no decorative
initial, and a failed image hides itself without moving the name. The number
and the issue date appear once each, in the header, and the client row is
labelled "Cliente:".
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

import pytest
from django.conf import settings
from django.test import override_settings
from django.urls import reverse
from django.utils.html import escape

from apps.accounts.models import User
from apps.company.tests.support import administrator, stored_logo, vendor
from apps.sales.models import Sale
from apps.sales.tests.audit_history import local_stamp
from apps.sales.tests.sale_setup import registered_sale_for
from tests.sessions import signed_in_as

pytestmark = pytest.mark.django_db

COMPANY_NAME = "Snacho's"
ESCAPED_COMPANY_NAME = escape(COMPANY_NAME)

#: Each receipt surface and the role that legitimately reaches it.
SURFACES = [
    pytest.param("sales:receipt", "vendor", id="vendor-receipt"),
    pytest.param("sales:created", "vendor", id="created"),
    pytest.param("sales:admin_sale_detail", "admin", id="admin-detail-print"),
    pytest.param("sales:admin_sale_receipt", "admin", id="admin-receipt"),
]

LogoState = Literal["none", "before", "after"]


def _receipt_markup(markup: str) -> str:
    """Return the shared receipt section of a rendered surface.

    The administrative detail renders its own "Recibo" row before the
    print-only copy, so counting the number on the whole page would be
    ambiguous. The section marker is the shared body's own boundary.
    """
    marker = "<section data-receipt-body"
    assert marker in markup, "the surface renders no shared receipt body"
    start = markup.index(marker)
    end = markup.index("</section>", start) + len("</section>")
    return markup[start:end]


def _logo_tag(body: str) -> str:
    """Return the receipt logo's opening tag, failing when it is absent."""
    found = re.search(r"<img\b[^>]*\bdata-receipt-logo\b[^>]*>", body)
    assert found is not None, "the receipt renders no logo image"
    return found.group(0)


def _surface(
    url_name: str,
    actor: str,
    *,
    logo: LogoState = "none",
) -> tuple[str, Sale]:
    """Render one receipt surface and return its markup and Sale.

    Args:
        url_name: The receipt surface's URL name.
        actor: ``"vendor"`` for the Vendor-owned screens, ``"admin"`` for the
            Administrator surfaces.
        logo: ``"none"`` leaves the company without a logo, ``"before"``
            stores one before the Sale is registered, and ``"after"`` stores
            it afterwards, which proves a historical Sale reads the current
            identity.

    Returns:
        The rendered document and the Sale it describes.
    """
    if logo == "before":
        stored_logo()
    vendor_actor = vendor()
    sale = registered_sale_for(vendor_actor)
    if logo == "after":
        stored_logo()
    user: User = administrator() if actor == "admin" else vendor_actor
    response = signed_in_as(user).get(reverse(url_name, args=[sale.pk]))
    assert response.status_code == 200
    return response.content.decode(), sale


class TestEveryReceiptSurface:
    """The four wrappers render the one shared identity header."""

    @pytest.mark.parametrize(("url_name", "actor"), SURFACES)
    def test_when_each_surface_renders_should_show_the_current_logo_and_name(
        self, url_name: str, actor: str
    ) -> None:
        with override_settings(COMPANY_NAME=COMPANY_NAME):
            html, _ = _surface(url_name, actor, logo="before")

        body = _receipt_markup(html)
        assert "data-receipt-identity" in body
        assert "data-receipt-logo" in body
        assert 'src="/empresa/logo/1/display/"' in body
        assert 'alt=""' in body
        assert "onerror=" in body
        assert ESCAPED_COMPANY_NAME in body
        assert "Comprobante de venta" in body
        assert "SnackSales" not in body

    @pytest.mark.parametrize(("url_name", "actor"), SURFACES)
    def test_when_each_surface_renders_should_show_number_and_date_once(
        self, url_name: str, actor: str
    ) -> None:
        with override_settings(COMPANY_NAME=COMPANY_NAME):
            html, sale = _surface(url_name, actor, logo="before")

        body = _receipt_markup(html)
        assert body.count(sale.receipt.number) == 1
        assert body.count(local_stamp(sale.receipt.generated_at)) == 1
        assert body.count("N&uacute;mero:") == 1
        assert body.count("Fecha:") == 1

    @pytest.mark.parametrize(("url_name", "actor"), SURFACES)
    def test_when_logo_is_stored_after_the_sale_should_show_the_current_identity(
        self, url_name: str, actor: str
    ) -> None:
        """The logo is stored after the Sale; the receipt still shows it."""
        with override_settings(COMPANY_NAME=COMPANY_NAME):
            html, _ = _surface(url_name, actor, logo="after")

        body = _receipt_markup(html)
        assert 'src="/empresa/logo/1/display/"' in body
        assert ESCAPED_COMPANY_NAME in body

    @pytest.mark.parametrize(("url_name", "actor"), SURFACES)
    def test_when_no_logo_exists_should_show_only_the_name(
        self, url_name: str, actor: str
    ) -> None:
        with override_settings(COMPANY_NAME=COMPANY_NAME):
            html, _ = _surface(url_name, actor, logo="none")

        body = _receipt_markup(html)
        assert ESCAPED_COMPANY_NAME in body
        assert "data-receipt-logo" not in body
        assert "<img" not in body


class TestReceiptHeaderContract:
    """The header's sizes, fallback and labels are fixed."""

    def test_when_logo_exists_should_size_it_for_screen_and_paper(self) -> None:
        with override_settings(COMPANY_NAME=COMPANY_NAME):
            html, _ = _surface("sales:receipt", "vendor", logo="before")

        body = _receipt_markup(html)
        tag = _logo_tag(body)
        assert "h-16 w-16" in tag
        assert "print:h-[24mm]" in tag
        assert "print:w-[24mm]" in tag
        assert "object-contain" in tag

    def test_when_the_logo_fails_to_load_should_hide_it_and_keep_the_name(
        self,
    ) -> None:
        with override_settings(COMPANY_NAME=COMPANY_NAME):
            html, _ = _surface("sales:receipt", "vendor", logo="before")

        body = _receipt_markup(html)
        assert "this.style.display='none'" in _logo_tag(body)
        assert ESCAPED_COMPANY_NAME in body

    def test_when_rendered_should_label_the_client_row_cliente(self) -> None:
        with override_settings(COMPANY_NAME=COMPANY_NAME):
            html, sale = _surface("sales:receipt", "vendor", logo="before")

        body = _receipt_markup(html)
        assert "Cliente:" in body
        assert "Negocio:" not in body
        assert sale.client_business_name in body

    def test_when_no_logo_exists_should_not_render_the_initial_fallback(
        self,
    ) -> None:
        """The initial belongs to screen navigation, never to the document."""
        template = (
            Path(settings.BASE_DIR) / "templates/sales/partials/receipt_body.html"
        ).read_text(encoding="utf-8")

        assert "company.initial" not in template
        assert "fallback_shape_class" not in template

    def test_when_confirmation_result_renders_should_reuse_the_shared_body(
        self,
    ) -> None:
        """The fifth consumer must not fork the receipt header."""
        template = (
            Path(settings.BASE_DIR) / "templates/sales/confirmation_result.html"
        ).read_text(encoding="utf-8")

        assert (
            '{% include "sales/partials/receipt_body.html" with show_bad=True %}'
            in template
        )
