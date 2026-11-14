"""Display rows for the Administrator inventory screens.

The Existencias list renders a Product together with its classified stock
state, the balance it may show and its latest ledger timestamp. Those are
display concerns - a Spanish label, an absent value where the domain has
no number - but they must be *derived* from the domain's classification
rather than recomputed by the template, which is exactly the move the
audit list makes in ``apps/audit/presentation.py``.

The whole-unit formatter lives here too, shared by the template filters and
the server-composed operation messages, and its signed companion renders the
individual count's difference; the list and the count page therefore agree on
``1.250`` and on the sign of a physical change.

A row also knows whether it is the one rendered as a pair (the open
expansion), because that is a fact about *which* row the screen is showing
rather than about the Product - the panel's own markup lives in the
template, next to the row it belongs to. The Conteo masivo shelf walk builds
its own row shape from the same annotated Product (existence, controllability
and the submitted result), so both list surfaces share one classification
and one unit convention.

The sidebar badge's shape lives here too: it is the count ``alert_count``
computed plus the sentence assistive technology receives, so the shell never
composes the pluralization the screen is responsible for.

The Vendor availability figures live here as well, next to the unit
formatter they use: the sale flow's product row shows the balance the
inventory read returned, and its cart line shows that same balance next to
the units still addable to *that* line. The second figure is the one
derivation this module owns for that surface - ``max(0, balance - quantity
already in the line)`` - and the labels are composed here too, so the
template never does arithmetic or re-translates a state, and a line already
above the balance can never render a negative figure.

Nothing here decides anything: the state comes from the ``stock_state``
annotation (``apps/inventory/services.py`` is the authority), and a row
only translates it into what a screen can render.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from django.forms.boundfield import BoundField
from django.urls import reverse

from apps.accounts.models import User
from apps.inventory.forms import StockBatchCountForm, batch_count_field_name
from apps.inventory.models import CountOutcome, StockMovement
from apps.inventory.services import CountResult, StockState, stock_state
from apps.products.models import Product
from apps.sales.access import can_view_sale

#: The sidebar entry the inventory alert badge belongs to. Declared here -
#: not in every caller - because the shell, the template tag and the Out-of-Band
#: refresh of the badge must all name the same navigation item.
INVENTORY_NAV_URL_NAME = "inventory:stocks"


def format_units(value: int | None) -> str:
    """Render a whole-unit quantity as ``1.250``, or ``—`` when absent.

    Shared by the ``units`` template filter and by the server-composed
    operation messages (the status region names the resulting balance in the
    same convention the table renders), so the screen has one definition of
    how a number looks.

    Args:
        value: An integer unit count, or ``None`` when the domain has no
            value to display (an uncontrolled product's balance and
            minimum).

    Returns:
        The quantity grouped with a dot thousands separator and no decimals
        (``"1.250"``), or ``"—"`` when ``value`` is ``None`` - an absent
        balance must never be rendered as a zero.
    """
    if value is None:
        return "\u2014"
    return f"{value:,}".replace(",", ".")


def format_signed_units(value: int) -> str:
    """Render a signed whole-unit difference as ``+1.250``, ``-2`` or ``0``.

    A count result names the physical difference it applied, and its sign is
    the direction of the change (ADR 0016), so the sign must survive the
    rendering. The digits keep the same grouping and unit convention as every
    other stock figure; only a positive value gains an explicit ``+``, because
    ``-`` and ``0`` already read correctly.

    Args:
        value: The signed difference in whole units.

    Returns:
        The difference with its sign and dot grouping (``"+1.250"``,
        ``"-2"``, ``"0"``).
    """
    if value > 0:
        return f"+{format_units(value)}"
    return format_units(value)


@dataclass(frozen=True, slots=True)
class VendorAvailability:
    """The informational stock figures a Vendor sees in the sale flow (S10).

    The figures are computed here, once, and the screen renders the labels
    verbatim - no template compares a quantity or re-translates a state. The
    product row shows the balance ("Disponible: N", or "Agotado" at zero);
    the cart line uses ``addable`` only to disable its ``+`` control. The short
    "Máximo disponible: N" note (UIX-039 / UIX-064) is transient: the input
    controller shows it after an over-stock attempt and hides it as soon as
    the value is valid, never exposing the internal arithmetic. The quantity
    is clamped to that same balance in the input, but nothing is reserved: the
    figures are the last read, and the confirmation remains the authority.

    Attributes:
        balance: The Product's physical balance, in whole units.
        addable: The units this cart line can still take,
            ``max(0, balance - quantity already in the line)``.
    """

    balance: int
    addable: int

    @property
    def is_out_of_stock(self) -> bool:
        """Whether the shelf is empty, which disables adding visually.

        Asks the domain's single classification instead of comparing the
        quantity to zero again. This read carries no minimum (the Vendor
        needs only "there is"/"there is not"), so a controlled balance can
        only classify ``out_of_stock`` or ``normal``.
        """
        return (
            stock_state(self.balance, None, is_control_active=True)
            is StockState.OUT_OF_STOCK
        )

    @property
    def product_label(self) -> str:
        """The product row's figure: ``Disponible: 1.250`` or ``Agotado``."""
        if self.is_out_of_stock:
            return "Agotado"
        return f"Disponible: {format_units(self.balance)}"

    @property
    def line_limit_reached(self) -> bool:
        """Whether this cart line can no longer take another unit.

        UIX-039 replaced the two internal stock figures the cart line used to
        print ("Existencia" and "Disponible para esta línea") with the compact
        stepper: the ``+`` control is disabled at the limit. UIX-064 made the
        limit note name the real ceiling instead of exposing the arithmetic;
        a zero balance and a line that already holds the whole balance both
        read as reached.
        """
        return self.addable == 0

    @property
    def line_limit_label(self) -> str:
        """The cart line's warning when it has reached the known stock.

        The Vendor sees the actual ceiling ("Máximo disponible: 58") and the
        note disappears as soon as the line goes back below it. A zero balance
        reads "Agotado" rather than naming a ceiling of zero.
        """
        if self.balance <= 0:
            return "Agotado"
        return f"Máximo disponible: {format_units(self.balance)}"


def vendor_availability(
    balance: int | None, in_line: int = 0
) -> VendorAvailability | None:
    """Build the Vendor availability of one Product, or None when unknown.

    Args:
        balance: The balance from
            :func:`apps.inventory.services.available_balances`, or None when
            the Product is not under active control - in which case there is
            no figure to show at all.
        in_line: The quantity already held by the cart line, zero for a
            product row.

    Returns:
        The render-ready availability, or None for an uncontrolled Product.
    """
    if balance is None:
        return None
    # A display derivation, never a reservation: a line at or above the
    # balance can still take 0 units, and its quantity is never rewritten.
    return VendorAvailability(balance=balance, addable=max(0, balance - in_line))


@dataclass(frozen=True, slots=True)
class InventoryAlertBadge:
    """The sidebar badge announcing Products that need attention.

    Attributes:
        count: How many Products are out of stock or low, already restricted
            by ``alert_count`` to active control and a commercially active
            Product.
        label: The Spanish sentence assistive technology receives instead of
            the bare number, so the alert is not conveyed by color or
            position alone ("3 productos requieren atención").
        url_name: The sidebar entry the badge belongs to. The shell compares
            it with each ``NavItem.url_name``, so the route literal lives in
            one place for the badge instead of being repeated in the template.
    """

    count: int
    label: str
    url_name: str


def build_alert_badge(count: int, *, url_name: str) -> InventoryAlertBadge | None:
    """Return the badge for ``count`` Products, or None when there is none.

    A count of zero is deliberately quiet: no badge markup is rendered at all,
    so a clean stock state says nothing rather than announcing "0". The
    visible number keeps the same whole-unit grouping as every other stock
    figure (``1.250``), and the accessible label spells out the singular when
    exactly one Product needs attention.

    Args:
        count: The alert population size, as returned by ``alert_count``.
        url_name: The sidebar entry the badge belongs to.

    Returns:
        The render-ready badge, or None when nothing needs attention.
    """
    if count <= 0:
        return None
    noun, verb = ("producto", "requiere") if count == 1 else ("productos", "requieren")
    return InventoryAlertBadge(
        count=count,
        label=f"{format_units(count)} {noun} {verb} atención",
        url_name=url_name,
    )


@dataclass(frozen=True, slots=True)
class StockRow:
    """One product line of the Existencias list.

    Attributes:
        product: The Product this row describes.
        state: Its classified stock state.
        state_label: The Spanish label of that state, taken from the
            vocabulary itself so a screen never re-translates it.
        balance: The balance to display, or None when the product is
            uncontrolled - a frozen balance is not a known stock, and an
            unknown stock must never render as a zero.
        min_level: The minimum to display, absent under the same rule as
            ``balance``.
        last_movement: The ledger's latest movement timestamp, or None
            when the product has no movements at all.
        is_open: Whether the screen renders this row as the pair (summary
            plus expansion) instead of collapsed. At most one row of a page
            carries it: the expansion endpoint names the row it opens.
    """

    product: Product
    state: StockState
    state_label: str
    balance: int | None
    min_level: int | None
    last_movement: datetime | None
    is_open: bool = False


def build_stock_rows(
    products: Iterable[Product], *, open_product_id: UUID | None = None
) -> list[StockRow]:
    """Return one display row per annotated Product.

    The queryset must carry the ``stock_state`` and ``last_movement``
    annotations - the contract of
    :func:`apps.inventory.services.with_stock_state` completed by the
    list's own last-movement subquery - and must select the balance row
    (``select_related("stock_level")``), so reading a controlled
    product's balance and minimum never costs a query per row.

    Args:
        products: The annotated Products, in the order they were read.
        open_product_id: The Product whose row is rendered as a pair. A
            value that matches no row simply opens nothing, so a stale or
            crafted identifier can never invent an expansion.

    Returns:
        The display rows, in that same order.
    """
    rows: list[StockRow] = []
    for product in products:
        # ``annotate()`` attributes are invisible to django-stubs: the
        # queryset contract above is what makes them present here, so the
        # annotated Product is read through ``Any`` instead of a suppression.
        annotated = cast(Any, product)
        state = StockState(annotated.stock_state)
        if state is StockState.UNCONTROLLED:
            balance = None
            min_level = None
        else:
            # Classified as controlled, so the left-joined balance row is
            # there (selected above, never queried per row).
            level = product.stock_level
            balance = level.quantity
            min_level = level.min_level
        rows.append(
            StockRow(
                product=product,
                state=state,
                state_label=state.label,
                balance=balance,
                min_level=min_level,
                last_movement=annotated.last_movement,
                is_open=product.pk == open_product_id,
            )
        )
    return rows


@dataclass(frozen=True, slots=True)
class BatchRowResult:
    """One submitted count, as the shelf walk's Resultado column renders it.

    Attributes:
        outcome: The BR-032 category the row came back as.
        label: The Spanish category label, taken from ``CountOutcome`` itself
            so a screen never re-translates the vocabulary.
        count: The submitted physical count, kept so an unresolved row can be
            offered back for correction after the redirect.
        message: The compact sentence the Resultado cell shows. Applied rows
            name the counted quantity and the resulting balance;
            already-applied rows say the movement was already recorded; a
            negative count gets the short rule sentence; conflict and other
            errors carry the service's own explanation.
        full_message: The complete service sentence, used as the badge's
            tooltip so the compact cell never hides the reason.
    """

    outcome: CountOutcome
    label: str
    count: int
    message: str
    full_message: str


@dataclass(frozen=True, slots=True)
class BatchCountRow:
    """One product line of the Conteo masivo page.

    Attributes:
        product: The Product this row describes.
        balance: The system existence to display, or None when the product
            is uncontrolled - an unknown stock is never rendered as zero.
        is_controlled: Whether the row accepts a count. Derived from the one
            classification, never from a second read of the control flag.
        field: The bound count field for this Product. It is disabled only for
            an uncontrolled row; a resolved outcome leaves it empty and
            editable for the next shelf walk.
        result: The submitted row's classification, or None on a plain GET
            and for Products that were not part of the submission.
    """

    product: Product
    balance: int | None
    is_controlled: bool
    field: BoundField
    result: BatchRowResult | None = None


def build_batch_row_result(result: CountResult) -> BatchRowResult:
    """Translate one classified count into the Resultado column's sentence.

    The resulting balance of an applied row is the movement's own
    ``balance_after`` - what this count left behind - never a later read that
    could race the write. An already-applied row reports the original
    movement as recorded; a conflict and an error carry the service's
    sentence unchanged, because BR-032's meaning and every refusal are the
    domain's to word. A negative count is the one error whose full sentence
    repeats the rule and the rejected value; the cell shows the short rule and
    keeps the service sentence in the badge tooltip.
    """
    if result.outcome == CountOutcome.APPLIED:
        movement = result.movement
        balance = movement.balance_after if movement is not None else None
        message = (
            f"Conteo: {format_units(result.count)}. "
            f"Existencia resultante: {format_units(balance)}."
        )
        full_message = message
    elif result.outcome == CountOutcome.ALREADY_APPLIED:
        message = (
            f"Conteo: {format_units(result.count)}. "
            "El movimiento ya estaba registrado; no se agregó otro."
        )
        full_message = message
    elif result.outcome == CountOutcome.ERROR and result.count < 0:
        message = "Debe ser mayor o igual a 0."
        full_message = result.message
    else:
        message = result.message
        full_message = message
    return BatchRowResult(
        outcome=result.outcome,
        label=result.outcome.label,
        count=result.count,
        message=message,
        full_message=full_message,
    )


def build_batch_count_rows(
    products: Iterable[Product],
    *,
    form: StockBatchCountForm,
    results: Mapping[UUID, BatchRowResult] | None = None,
) -> list[BatchCountRow]:
    """Return one shelf-walk row per annotated Product.

    The queryset must carry the ``stock_state`` annotation and select the
    balance row, the same contract the Existencias list uses, so the page
    classifies and reads every Product without a query per row. Only an
    uncontrolled Product renders its field disabled: counting never activates
    control, while a resolved row is cleared by the view so the next shelf
    walk can start immediately.

    Args:
        products: The annotated Products, in render order.
        form: The batch form whose per-Product fields the rows bind to.
        results: The classified rows keyed by Product, or None on a plain
            GET. A duplicated Product keeps the last classification for
            display; the service has already refused every one of its rows,
            and the screen never invents a second field for it.

    Returns:
        The display rows, in that same order.
    """
    classified = results or {}
    rows: list[BatchCountRow] = []
    for product in products:
        # Same django-stubs blind spot as the list: the annotation is part of
        # the builder's queryset contract, not an attribute of the model.
        annotated = cast(Any, product)
        state = StockState(annotated.stock_state)
        is_controlled = state is not StockState.UNCONTROLLED
        if not is_controlled:
            form.disable(product.pk)
        result = classified.get(product.pk)
        field = form[batch_count_field_name(product.pk)]
        if field.errors or (
            result is not None and result.outcome == CountOutcome.ERROR
        ):
            form.mark_invalid(product.pk)
        rows.append(
            BatchCountRow(
                product=product,
                balance=product.stock_level.quantity if is_controlled else None,
                is_controlled=is_controlled,
                field=field,
                result=result,
            )
        )
    return rows


@dataclass(frozen=True, slots=True)
class MovementRow:
    """One line of the read-only movement ledger.

    Attributes:
        movement: The stored ``StockMovement``, with its Product, Sale and
            author already selected by the list query.
        kind_label: The movement kind's Spanish label, taken from the model's
            closed vocabulary so the screen never re-translates or invents a
            kind.
        sale_label: The Sale's receipt number (the business identifier), the
            Sale's own string when it has no receipt, or empty when the
            movement carries no Sale reference.
        sale_url: The Sale detail URL, or None when this viewer would not be
            allowed to open that Sale. The view resolves the permission once
            per page; the row never queries.
        author: The actor's full name, falling back to the email when the
            name is blank, or empty for a system/sale-derived row.
    """

    movement: StockMovement
    kind_label: str
    sale_label: str
    sale_url: str | None
    author: str


def build_movement_rows(
    movements: Iterable[StockMovement],
    *,
    viewer: User,
    effective: set[str],
) -> list[MovementRow]:
    """Return one display row per ledger movement.

    The queryset must select the Product, the Sale (with its Receipt) and the
    author, so rendering a page never costs a query per row. The Sale
    reference asks the shared :func:`apps.sales.access.can_view_sale` predicate
    once per row, passing the permissions the page already read, so the link
    rule cannot drift from the route's own ownership rule and still costs no
    query per row. A link that would answer 404 is never rendered.

    Args:
        movements: The ledger rows, in the order they were read.
        viewer: The acting User, for the ownership and active-account halves
            of the Sale link rule.
        effective: The viewer's effective catalog permissions, read once by
            the view.

    Returns:
        The display rows, in that same order.
    """
    rows: list[MovementRow] = []
    for movement in movements:
        sale = movement.sale
        sale_label = ""
        sale_url: str | None = None
        if sale is not None:
            # ``getattr`` is how a missing reverse one-to-one is read without
            # raising; with ``select_related("sale__receipt")`` this is the
            # row already loaded, never a query.
            receipt = getattr(sale, "receipt", None)
            sale_label = receipt.number if receipt is not None else str(sale)
            if can_view_sale(viewer, sale, effective=effective):
                sale_url = reverse("sales:admin_sale_detail", args=[sale.pk])
        actor = movement.actor
        author = "" if actor is None else actor.get_full_name().strip() or actor.email
        rows.append(
            MovementRow(
                movement=movement,
                kind_label=movement.get_kind_display(),
                sale_label=sale_label,
                sale_url=sale_url,
                author=author,
            )
        )
    return rows
