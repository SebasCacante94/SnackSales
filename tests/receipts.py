"""Shared reads of a Sale's Receipt surfaces.

The Receipt is one shared body rendered by four wrappers: the Vendor's
in-shell copy, the post-registration page, the print-only clone of the
Administrator detail and the Administrator's standalone document. Every
receipt suite needs the same two-step read - sign in, GET the wrapper, keep
the whole document or only ``#main-content`` - and those helpers had been
copied per module. They live here, next to ``tests/sessions.py``, for the same
reason: the surface list is one fact and a fifth copy would be one more place
to fix when a route changes.
"""

from __future__ import annotations

from django.urls import reverse

from apps.accounts.models import User
from apps.sales.models import Sale
from tests.markup import page_body
from tests.sessions import signed_in_as


def vendor_receipt_page(user: User, sale: Sale) -> str:
    """Return the Vendor's in-shell receipt as a full document."""
    return _get(user, "sales:receipt", sale)


def vendor_receipt_body(user: User, sale: Sale) -> str:
    """Return the Vendor's in-shell receipt without the Application Shell."""
    return page_body(vendor_receipt_page(user, sale))


def created_receipt_body(user: User, sale: Sale) -> str:
    """Return the post-registration receipt without the Application Shell."""
    return page_body(_get(user, "sales:created", sale))


def admin_receipt_page(user: User, sale: Sale) -> str:
    """Return the Administrator's standalone receipt document."""
    return _get(user, "sales:admin_sale_receipt", sale)


def admin_detail_body(user: User, sale: Sale) -> str:
    """Return the Administrator sale detail without the Application Shell."""
    return page_body(_get(user, "sales:admin_sale_detail", sale))


def print_only_receipt(body: str) -> str:
    """Return the print-only receipt clone at the end of a detail screen.

    The clone is the last element of ``#main-content``, so the tail of the
    body is exactly the paper copy. Passing the detail body keeps the caller
    from having to know the marker.
    """
    marker = "data-sale-detail-print"
    start = body.find(marker)
    assert start != -1, "the detail renders no print-only receipt"
    return body[start:]


def _get(user: User, url_name: str, sale: Sale) -> str:
    """GET one receipt wrapper as ``user`` and return the document."""
    response = signed_in_as(user).get(reverse(url_name, args=[sale.pk]))
    assert response.status_code == 200
    return response.content.decode()
