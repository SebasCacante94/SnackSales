"""Who may open a Sale.

The shared sale-detail route answers a Vendor holding ``sales.view_own`` for
their own Sales and an Administrator holding ``sales.view_all`` for any Sale;
a non-owner without the all-sales scope gets a 404 so the route never leaks
which Sale UUIDs exist (BR-007). The rule is written once here because more
than the view itself needs it: the inventory ledger decides per movement
whether a Sale reference may be a link, and a link that would 404 must never
be rendered.

This is a pure predicate, not an authorization service: the routes still gate
on the catalog codenames and the services still enforce ownership on writes.
"""

from __future__ import annotations

from apps.accounts.models import User
from apps.accounts.permissions import get_effective_permissions
from apps.sales.models import Sale


def can_view_sale(user: User, sale: Sale, *, effective: set[str] | None = None) -> bool:
    """Return whether ``user`` would be allowed to open ``sale``'s detail.

    Args:
        user: The acting User.
        sale: The Sale whose detail page is being considered.
        effective: The user's effective catalog permissions, when the caller
            has already read them once for a whole list. ``None`` reads them
            here; a per-row caller should pass the set so a page pays one
            read, not one per movement.

    Returns:
        True when the user holds ``sales.view_all``, or owns the Sale and
        holds ``sales.view_own``; False for an inactive user or any other
        combination. This matches ``sales:admin_sale_detail``'s gate plus
        ``_load_sale_for_actor``'s ownership rule, so a link rendered from
        this answer resolves and a plain-text reference never hides one that
        would have resolved.
    """
    if not user.is_active:
        return False
    permissions = (
        effective if effective is not None else get_effective_permissions(user)
    )
    if "sales.view_all" in permissions:
        return True
    return sale.vendor_id == user.pk and "sales.view_own" in permissions
