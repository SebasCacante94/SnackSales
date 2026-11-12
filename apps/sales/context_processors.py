"""Shell-wide Sale Cart indicators for the sidebar (UIX-065).

The sidebar renders on every business page, so this processor deliberately
reads only the session: it exposes whether the signed-in User has an owned,
live Sale Cart and whether it contains assembled lines. It never resolves the
Client, prices or totals - the Vendor Home's card already owns that preview -
so the badge costs no database query.

A foreign or expired cart is dropped by the shared ownership accessor, exactly
as every other cart touch does. The Home remains the only surface that explains
that loss; other pages only need the honest "no draft" answer.
"""

from __future__ import annotations

from typing import Any

from django.http import HttpRequest

from apps.accounts.models import User
from apps.sales.cart import cart_has_items, read_owned_cart


def sale_cart_indicator(request: HttpRequest) -> dict[str, Any]:
    """Return the sidebar's Sale Cart flags for the authenticated User."""
    user = getattr(request, "user", None)
    if not isinstance(user, User) or not user.is_active:
        return {
            "active_sale_cart": False,
            "active_sale_cart_has_items": False,
        }
    cart = read_owned_cart(request.session, actor_id=user.pk).cart
    if cart is None:
        return {
            "active_sale_cart": False,
            "active_sale_cart_has_items": False,
        }
    return {
        "active_sale_cart": True,
        "active_sale_cart_has_items": cart_has_items(cart),
    }
