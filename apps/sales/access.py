"""Who may open or write a Sale.

The shared sale-detail route answers a Vendor holding ``sales.view_own`` for
their own Sales and an Administrator holding ``sales.view_all`` for any Sale;
a non-owner without the all-sales scope gets a 404 so the route never leaks
which Sale UUIDs exist (BR-007). The rule is written once here because more
than the view itself needs it: the inventory ledger decides per movement
whether a Sale reference may be a link, and a link that would 404 must never
be rendered.

Writes have their own decision, deliberately separate from the read scope:
``sale_action_decision`` answers whether an actor may modify or cancel a Sale
by resolving the matching ``*_all`` / ``*_own`` catalog codenames against the
Actor's effective permissions. The detail screens use exactly the same answer
to decide whether to offer Modify/Cancel, so the button and the endpoint can
never disagree, and the services use it to raise the existing permission and
ownership errors. ``can_view_sale`` remains the read predicate; holding
``sales.view_all`` never implies the write scope.
"""

from __future__ import annotations

from typing import Literal

from apps.accounts.models import User
from apps.accounts.permissions import get_effective_permissions
from apps.sales.models import Sale

SaleActionDecision = Literal["all", "own", "not_permitted", "not_owner"]
"""The effective write decision for one action on one Sale.

``all``: the actor holds the ``*_all`` codename and may act on any Sale.
``own``: the actor holds the ``*_own`` codename and owns this Sale.
``not_owner``: the actor holds only ``*_own`` and did not register this Sale.
``not_permitted``: the actor holds neither codename (or is inactive).
"""

SaleAction = Literal["update", "cancel"]


def _effective_permissions(user: User, effective: set[str] | None) -> set[str]:
    """Return the actor's effective permissions, inactive users held to none.

    Both the read predicate and the write decision must treat an inactive
    account as holding nothing (the same rule as ``has_permission``), even
    when a caller passes a previously-read set. Keeping that guard in one
    place is what makes the two decisions agree on the actor's state.
    """
    if not user.is_active:
        return set()
    return effective if effective is not None else get_effective_permissions(user)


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
    permissions = _effective_permissions(user, effective)
    if "sales.view_all" in permissions:
        return True
    return sale.vendor_id == user.pk and "sales.view_own" in permissions


def sale_action_decision(
    user: User,
    sale: Sale,
    action: SaleAction,
    *,
    effective: set[str] | None = None,
) -> SaleActionDecision:
    """Return the scope in which ``user`` may perform ``action`` on ``sale``.

    This is the single write-authorization decision. The detail screens map it
    to ``can_update`` / ``can_cancel`` and the services map it to
    ``SaleOperationNotPermittedError`` / ``SaleNotOwnedByVendorError``, so a
    button is offered exactly when the endpoint would accept it. The scope is
    resolved from the effective permissions (Groups, direct grants and revokes
    already applied by ``get_effective_permissions``) and the ``*_all`` scope
    always wins over ownership, matching FR-021.

    Args:
        user: The acting User.
        sale: The Sale being targeted.
        action: The operation's short verb, selecting the ``sales.<action>_all``
            / ``sales.<action>_own`` codenames.
        effective: The user's effective catalog permissions when the caller has
            already read them once for a screen or a batch of rows. ``None``
            reads them here.

    Returns:
        ``all`` when the actor holds the matching ``*_all`` codename, ``own``
        when they hold ``*_own`` and registered this Sale, ``not_owner`` when
        they hold only ``*_own`` but the Sale belongs to somebody else, and
        ``not_permitted`` when the actor is inactive or holds neither codename.
    """
    permissions = _effective_permissions(user, effective)
    if f"sales.{action}_all" in permissions:
        return "all"
    if f"sales.{action}_own" not in permissions:
        return "not_permitted"
    if sale.vendor_id != user.pk:
        return "not_owner"
    return "own"
