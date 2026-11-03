"""The shell sidebar's inventory alert badge (inventory-admin ticket 09).

The Inventario entry is the one navigation item that carries a live signal:
the number of Products that are under active stock control, commercially
active, and out of stock or low (FR-045). The badge is deliberately quiet
about everything else - a zero count renders no markup, an uncontrolled
Product is never "agotado", and a commercially inactive Product never alerts
even when its frozen balance is critical.

This is the project's first template tag that reads the database, and it is
kept narrow on purpose:

- **The shell has already authorized the viewer.** The tag does not re-read
  the effective permission set; it asks only when ``sidebar_nav`` contains
  the ``inventory:stocks`` entry, which ``sidebar_groups_for`` produced by
  filtering the catalog on ``inventory.view``. A viewer without that codename
  never reaches the count at all, so the page pays no inventory query for
  information it cannot show. This is a rendering decision, not a security
  boundary: the Inventario route answers 403 on its own, and the number is a
  non-sensitive aggregate that names no Product.
- **Only full page loads pay it.** The Application Shell navigates with
  ``hx-select="#main-content"``, so a boosted navigation never re-renders
  the sidebar. Counting on an HTMX request would compute a number the client
  immediately discards, so the tag answers nothing there and the badge keeps
  its last full-load value until the next full load - the accepted staleness
  that buys "no polling, no timers, no sockets".
- **One count, no writes.** The read is ``apps.inventory.services.alert_count``,
  a single aggregate over the same ``with_stock_state`` classification the
  Existencias list renders.
- **A screen may hand the count over.** The Dashboard already computes the
  two alert counters in its Existencias section (ticket 10); when its view
  puts ``inventory_alert_count`` in the context, the tag renders that number
  instead of counting again, so the full GET does not pay a second inventory
  read. Any other screen, or a dashboard without the section, falls back to
  the service's own count. The handed-over value is a render input, not an
  authorization decision: the sidebar entry and the section are both already
  gated by ``inventory.view``.
"""

from __future__ import annotations

from collections.abc import Iterable

from django import template
from django.http import HttpRequest
from django.template.context import Context

from apps.accounts.navigation import SidebarGroup
from apps.inventory.presentation import InventoryAlertBadge, build_alert_badge
from apps.inventory.services import alert_count

register = template.Library()

#: The sidebar URL name whose entry carries the badge. It is also the proof
#: that the shell resolved ``inventory.view`` for this viewer: an entry
#: without that codename is filtered out of ``sidebar_nav``.
INVENTORY_NAV_URL_NAME = "inventory:stocks"


def _is_htmx_request(request: HttpRequest) -> bool:
    """Return whether ``request`` is an in-shell HTMX navigation.

    Reads the header directly rather than ``request.htmx`` because
    django-htmx's attribute is not typed under mypy strict - the same helper
    the inventory, sales, accounts and audit views use.
    """
    return request.headers.get("HX-Request") == "true"


def _inventory_entry_is_visible(sidebar_nav: Iterable[SidebarGroup]) -> bool:
    """Return whether the resolved sidebar carries the Inventario entry.

    ``sidebar_nav`` is the ``tuple[SidebarGroup, ...]`` every shell view hands
    to the template (``sidebar_groups_for``), already filtered by effective
    permissions. An absent or empty value means the shell rendered no
    navigation for this viewer, so there is nothing to badge either.
    """
    return any(
        item.url_name == INVENTORY_NAV_URL_NAME
        for group in sidebar_nav
        for item in group.items
    )


@register.simple_tag(takes_context=True)
def inventory_alert_badge(context: Context) -> InventoryAlertBadge | None:
    """Return the sidebar badge, or None when nothing should be rendered.

    Called once per full page load by ``components/sidebar.html`` and stored in
    the template's own variable, so the count is paid once and the markup
    renders only where the Inventario entry is.

    Args:
        context: The template context. ``request`` is required (a template
            rendered without one - a unit render - gets no badge and no
            query), and ``sidebar_nav`` is the shell's resolved navigation.

    Returns:
        The badge carrying its count and accessible label, or None for an HTMX
        request, a viewer without the Inventario entry, or a count of zero.
    """
    request = context.get("request")
    if not isinstance(request, HttpRequest) or _is_htmx_request(request):
        return None
    user = request.user
    if not getattr(user, "is_authenticated", False):
        return None
    sidebar_nav: tuple[SidebarGroup, ...] = context.get("sidebar_nav") or ()
    if not _inventory_entry_is_visible(sidebar_nav):
        return None
    # The Dashboard hands its section's two counters over so this page pays no
    # second inventory read. ``None``/missing means "count it here"; a real
    # zero is a valid hand-over and must not trigger a query either.
    handed_over = context.get("inventory_alert_count")
    count = handed_over if isinstance(handed_over, int) else alert_count()
    return build_alert_badge(count, url_name=INVENTORY_NAV_URL_NAME)
