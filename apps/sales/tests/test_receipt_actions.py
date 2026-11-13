"""Closing actions on the receipt the Vendor just created (ticket 08).

The created page ends the Nueva venta flow with two ways out: start the next
sale (the primary action) or print this receipt through the browser's own
print dialog over the existing print styles. The sidebar already owns access
to Inicio and Mis ventas, so the receipt does not repeat that navigation
(UIX-070). The receipt itself is untouched - still the internal, read-time
rendering of the frozen data - so this ticket adds the chrome around it and
nothing else: no PDF, no fiscal data, no server-side generation, no sharing
(US 65-71).

"Nueva venta" is a POST, not a link: it is the explicit act of declaring the
registration on screen finished, and that act - and only that act - retires
the recovery reference ticket 07 left behind (US 56). Opening or reloading
the registration screen, sidebar included, is navigation and must leave the
reference alone, so a lost response stays retryable exactly as ticket 07
documented it (US 55). The same navigation must equally leave an
in-progress cart alone: navigation decides nothing, so it discards neither
of the two session facts the flow runs on.

Everything is asserted through the Vendor sales views with the Django test
client - the markup the screen renders, the session state it leaves behind
and the resulting redirects - never through a template tag or an internal
helper.
"""

from __future__ import annotations

import re
from typing import cast

import pytest
from django.test import Client as HttpClient
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import AdministratorFactory, VendorFactory
from apps.sales.models import Sale
from apps.sales.tests.armed_cart import ArmedSaleCart, arm_sale_cart, with_foreign_cart
from apps.sales.views import LAST_CONFIRMED_SALE_KEY, SESSION_CART_KEY
from tests.markup import control_opening_tag, page_head
from tests.sessions import DEFAULT_PASSWORD, screen_markup, signed_in_as

pytestmark = pytest.mark.django_db

#: Wording a confirmation with nothing to confirm falls back on (ticket 07).
#: Pinned here because this ticket's whole point is that the receipt the
#: Vendor walked away from is *not* the answer to the next attempt.
NO_PROGRESS_WORDING = "No hay ninguna venta en curso"


def _actions_row(markup: str) -> str:
    """Return the whole action row of the created page, divs included.

    That row is the only element of this screen carrying controls, and the
    shell's ``@media print`` rule hides exactly the ``.shell-nav-actions``
    class it wears - so "what the printed copy contains" is the page minus
    this element, which is what the no-buttons acceptance really asks for.
    The slice counts opening and closing ``div``s rather than stopping at the
    first ``</div>``, so a wrapper nested inside the row later cannot silently
    truncate it.

    Args:
        markup: The ``#main-content`` region of the created page.

    Returns:
        The complete action-row element, from its opening tag to its close.

    Raises:
        AssertionError: If the screen renders no action row at all, or
        leaves one unclosed - both mean the caller is not looking at the
        page this module tests.
    """
    opening = re.search(r"<div[^>]*\bshell-nav-actions\b[^>]*>", markup)
    assert opening is not None, "the created page hides no action row on print"
    rest = markup[opening.start() :]
    depth = 0
    for token in re.finditer(r"</?div\b[^>]*>", rest):
        depth += -1 if token.group(0).startswith("</") else 1
        if depth == 0:
            return rest[: token.end()]
    raise AssertionError("the action row is never closed")


def _messages_region(markup: str) -> str | None:
    """Return the receipt's transient message block, if it rendered one.

    The block lives above the action row and carries a close control, so it is
    a second region the print rule must hide. It is optional: the receipt only
    shows it when the confirmation queued a message.
    """
    opening = re.search(r"<div[^>]*\bdata-messages\b[^>]*>", markup)
    if opening is None:
        return None
    rest = markup[opening.start() :]
    depth = 0
    for token in re.finditer(r"</?div\b[^>]*>", rest):
        depth += -1 if token.group(0).startswith("</") else 1
        if depth == 0:
            return rest[: token.end()]
    raise AssertionError("the message region is never closed")


def _new_sale_form_action(markup: str) -> str:
    """Return where the receipt's primary "Nueva venta" action posts.

    The action is a form, not a link: retiring the previous registration's
    reference is a state change, so it travels as a POST (with the CSRF
    token the form carries) the way every other write in this flow does.

    Args:
        markup: The ``#main-content`` region of the created page.

    Returns:
        The form's ``action`` URL.

    Raises:
        AssertionError: If the button is missing, is not inside a form, or
        its form posts nowhere.
    """
    control = control_opening_tag(markup, "Nueva venta")
    start = markup.rfind("<form", 0, markup.index(control))
    assert start != -1, "the Nueva venta action is not a form"
    opening = markup[start : markup.index(">", start) + 1]
    match = re.search(r'action="([^"]+)"', opening)
    assert match is not None, "the Nueva venta form posts nowhere"
    return match.group(1)


def _created_body(setup: ArmedSaleCart) -> str:
    """Return the ``#main-content`` of the receipt page of the one Sale."""
    sale = Sale.objects.get()
    return screen_markup(setup.http.get(reverse("sales:created", args=[sale.pk])))


class TestTheReceiptOffersItsFlowClosingActions:
    """The two ways out of the flow, on the screen that ends it (US 68-70)."""

    def test_the_created_page_offers_the_two_actions(self) -> None:
        """Nueva venta first and Imprimir second, with no third exit.

        Order is the layout contract: "Nueva venta" is the primary action of
        the screen and the one a thumb reaches first, so it leads the row.
        The sidebar owns access to Inicio and Mis ventas (UIX-070).
        """
        setup = arm_sale_cart()
        setup.confirm()
        body = _created_body(setup)

        row = _actions_row(body)

        assert row.index("Nueva venta") < row.index("Imprimir")
        assert "Ver en Mis ventas" not in row

    def test_new_sale_is_the_primary_control_and_starts_a_new_sale(self) -> None:
        """The primary action is the filled one, and it posts to its own route.

        A form rather than an anchor, because following it discards state
        (the cart and the previous recovery reference) - which a GET must
        never do. It stays visually the leading control of the row.
        """
        setup = arm_sale_cart()
        setup.confirm()
        body = _created_body(setup)

        control = control_opening_tag(body, "Nueva venta")

        assert 'type="submit"' in control
        assert "bg-blue-600" in control
        assert _new_sale_form_action(body) == reverse("sales:new_sale")

    def test_new_sale_carries_the_csrf_token(self) -> None:
        """The form ships the token Django's middleware will demand."""
        setup = arm_sale_cart()
        setup.confirm()
        body = _created_body(setup)

        assert "csrfmiddlewaretoken" in _actions_row(body)

    def test_imprimir_asks_the_browser_to_print(self) -> None:
        """The browser's own dialog, not a server-rendered file (US 69).

        The whole ticket rules out server-side PDF generation: the receipt
        keeps its existing print styles and printing is one browser call.
        """
        setup = arm_sale_cart()
        setup.confirm()
        body = _created_body(setup)

        printing = control_opening_tag(body, "Imprimir")

        assert 'onclick="window.print()"' in printing
        assert "border-gray-300" in printing


class TestWhatThePrintedCopyCarries:
    """The printed receipt is the receipt, not the screen around it (US 69)."""

    def test_the_only_controls_on_the_screen_live_in_print_hidden_regions(
        self,
    ) -> None:
        """A printed copy can carry no button, form or link.

        Two screen regions can carry controls: the action row and the transient
        confirmation message, which has its own close button. Both declare the
        class the shell's print rule hides, so removing them from the markup is
        exactly the subtraction printing performs: whatever still holds a
        control is a control that would reach the paper.
        """
        setup = arm_sale_cart()
        setup.confirm()
        sale = Sale.objects.get()
        body = _created_body(setup)

        row = _actions_row(body)
        messages = _messages_region(body)
        assert messages is not None, "the confirmation message never rendered"
        assert "no-print" in messages[: messages.index(">") + 1]
        printed = body.replace(row, "", 1).replace(messages, "", 1)

        assert "shell-nav-actions" in row
        assert "<button" not in printed
        assert "<form" not in printed
        assert "<a " not in printed
        assert sale.receipt.number in printed

    def test_the_shell_really_hides_the_action_row_on_print(self) -> None:
        """The classes this screen relies on must be in the shell's print rule.

        The row hides under ``.shell-nav-actions`` and the receipt region is
        left alone, so the contract the printed copy depends on is pinned
        where it lives - along with ``.no-print``, the shared "never on
        paper" name both receipt surfaces wear (the standalone
        ``admin_sale_receipt.html`` defines that one for itself, since it is
        not served through this shell).
        """
        setup = arm_sale_cart()
        setup.confirm()
        sale = Sale.objects.get()
        response = setup.http.get(reverse("sales:created", args=[sale.pk]))

        head = page_head(response.content.decode())

        assert re.search(r"@media print\s*\{[^}]*\.shell-nav-actions", head)
        assert re.search(r"@media print\s*\{[^}]*\.no-print\b", head)


class TestOnlyTheExplicitActionClosesTheRecovery:
    """What retires the reference ticket 07 left open, and what must not."""

    def test_following_the_action_drops_the_recovery_reference(self) -> None:
        """The POST behind the action retires the marker, on its own (US 56).

        Not the screen behind it: the reference belongs to a registration the
        Vendor has just declared finished, so it is the declaration that
        ends it - before any Client of the next sale is picked.
        """
        setup = arm_sale_cart()
        setup.confirm()
        sale = Sale.objects.get()
        assert setup.session[LAST_CONFIRMED_SALE_KEY] == str(sale.pk)
        body = _created_body(setup)

        response = setup.http.post(_new_sale_form_action(body))

        assert response.status_code == 302
        assert response["Location"] == reverse("sales:create")
        assert LAST_CONFIRMED_SALE_KEY not in setup.session

    def test_a_confirmation_after_it_never_resurrects_the_previous_receipt(
        self,
    ) -> None:
        """The old receipt stops being an answer the moment the flow restarts.

        Without the invalidation, a confirmation finding no cart would
        redirect to the receipt of the previous sale - a false success that
        reads as "this sale was registered" when nothing was submitted.
        """
        setup = arm_sale_cart()
        setup.confirm()
        sale = Sale.objects.get()
        body = _created_body(setup)

        setup.http.post(_new_sale_form_action(body))
        retried = setup.confirm()

        assert retried["Location"] == reverse("sales:create")
        assert Sale.objects.count() == 1
        page = screen_markup(setup.http.get(retried["Location"]))
        assert NO_PROGRESS_WORDING in page
        assert sale.receipt.number not in page

    def test_the_action_leaves_the_vendor_at_the_first_step(self) -> None:
        """Following it restarts the flow: no client, the search step (US 68)."""
        setup = arm_sale_cart()
        setup.confirm()
        body = _created_body(setup)

        response = setup.http.post(_new_sale_form_action(body))

        page = screen_markup(setup.http.get(response["Location"]))
        assert "Selecciona un cliente" in page

    def test_opening_or_reloading_the_screen_keeps_the_reference(self) -> None:
        """A GET consumes nothing, so a lost response survives navigation.

        Opening the registration screen - and reloading it, which is the
        reflex after a confirmation whose answer never arrived - must leave
        the reference exactly where ticket 07 put it: the retry that follows
        still reaches the receipt of the Sale that was really registered
        (US 55).
        """
        setup = arm_sale_cart()
        setup.confirm()
        sale = Sale.objects.get()

        setup.http.get(reverse("sales:create"))
        setup.http.get(reverse("sales:create"))

        assert setup.session[LAST_CONFIRMED_SALE_KEY] == str(sale.pk)
        retried = setup.confirm()
        assert retried["Location"] == reverse("sales:created", args=[sale.pk])

    def test_the_sidebar_entry_keeps_the_reference(self) -> None:
        """The shell's own "Nueva venta" is navigation, not a declaration.

        Every other way into the registration screen has to reach the same
        GET, so pinning the sidebar's target to that URL is what proves no
        parallel entry point can retire the reference behind the Vendor's
        back - and a trip through it still leaves the retry working.
        """
        setup = arm_sale_cart()
        setup.confirm()
        sale = Sale.objects.get()
        created = setup.http.get(
            reverse("sales:created", args=[sale.pk])
        ).content.decode()

        anchor = re.search(r'<a\b[^>]*data-nav-name="sales:create"[^>]*>', created)
        assert anchor is not None, "the shell offers no Nueva venta entry"
        href = re.search(r'href="([^"]+)"', anchor.group(0))
        assert href is not None
        assert href.group(1) == reverse("sales:create")

        setup.http.get(href.group(1))

        assert setup.session[LAST_CONFIRMED_SALE_KEY] == str(sale.pk)
        retried = setup.confirm()
        assert retried["Location"] == reverse("sales:created", args=[sale.pk])

    def test_getting_the_new_sale_endpoint_keeps_the_reference(self) -> None:
        """A stray GET is refused outright, so nothing can consume it."""
        setup = arm_sale_cart()
        setup.confirm()
        sale = Sale.objects.get()

        response = setup.http.get(reverse("sales:new_sale"))

        assert response.status_code == 405
        assert setup.session[LAST_CONFIRMED_SALE_KEY] == str(sale.pk)


class TestTheActionAlsoDiscardsTheCart:
    """The other half of the same POST: no cart survives the action (US 68).

    Starting over means an empty slot, not only an unremembered one - the
    two session facts are cleared by the one endpoint, so both halves need
    pinning. They are pinned by two tests because a real session never holds
    them together: a cart is born by the one POST that picks a Client, and
    that POST already drops the reference (ticket 07).
    """

    def test_a_cart_started_after_the_receipt_is_discarded(self) -> None:
        """A cart left in progress goes too, with its lines and its key.

        The receipt can stay open while the next sale has already begun -
        another tab, or a Client picked after this receipt was rendered - so
        what the action returns has to be the empty first step: that attempt's
        client, lines and idempotency key must not outlive it (US 68), or the
        "new" sale would start from the old one's state.
        """
        setup = arm_sale_cart()
        setup.confirm()
        sale = Sale.objects.get()
        setup.http.get(reverse("sales:created", args=[sale.pk]))
        setup.http.post(reverse("sales:new_sale"))
        # The next sale has begun since the receipt was rendered: its cart
        # comes into existence through the very POST that picks the Client.
        setup.http.post(reverse("sales:select_client", args=[setup.client_obj.pk]))
        assert SESSION_CART_KEY in setup.session
        # Which is also where ticket 07's reference is dropped.
        assert LAST_CONFIRMED_SALE_KEY not in setup.session
        body = _created_body(setup)

        response = setup.http.post(_new_sale_form_action(body))

        assert response.status_code == 302
        assert response["Location"] == reverse("sales:create")
        assert SESSION_CART_KEY not in setup.session

    def test_a_foreign_cart_is_discarded_and_explained_on_the_way(self) -> None:
        """The cart half obeys the ownership rule, and the notice stays visible.

        A disturbed session can hand this endpoint a cart somebody else
        built; it is dropped under the same rule every cart-modifying
        endpoint applies (US 61-63), and the explanation must reach the
        Vendor as a rendered notice - this endpoint's answer is a navigation,
        so a fragment handed back instead would be filtered out by the
        shell's ``hx-select`` and the click would read as dead. Nothing of
        the other User - client, products, amounts - may reach that notice.
        """
        owner = cast(User, VendorFactory())
        setup = arm_sale_cart(user=owner)
        setup.confirm()
        sale = Sale.objects.get()
        # From here this is the same state as the test above - a cart born
        # after the receipt was rendered - now handed to a different User by a
        # disturbed session.
        setup.http.get(reverse("sales:created", args=[sale.pk]))
        setup.http.post(reverse("sales:new_sale"))
        setup.http.post(reverse("sales:select_client", args=[setup.client_obj.pk]))
        theirs = with_foreign_cart(cast(User, VendorFactory()), setup)

        response = theirs.post(reverse("sales:new_sale"))

        assert response.status_code == 302
        assert response["Location"] == reverse("sales:create")
        assert SESSION_CART_KEY not in theirs.session
        page = screen_markup(theirs.get(response["Location"]))
        assert "se descartó" in page
        assert "Cambiar cliente" not in page
        assert "Productos disponibles" not in page
        assert "Papas Limón" not in page
        assert owner.get_full_name() not in page


class TestPlainNavigationDiscardsNothing:
    """Arriving at the screen is navigation, and navigation decides nothing.

    The mirror of the two classes above: while the explicit POST discards
    the cart and retires the reference, plainly opening the registration
    screen, reloading it or following the sidebar's own entry must leave
    both session facts exactly where they were. Each fact gets its own test
    because a real session never holds the two at once - a cart is born by
    the POST that picks a Client, and that POST already drops the reference
    (ticket 08) - so the reference half is pinned by the tests above on the
    post-registration state, and the cart half here on the armed one.
    """

    def test_navigating_to_the_screen_when_a_cart_is_armed_should_keep_it(
        self,
    ) -> None:
        """Open, reload and the sidebar entry leave the cart armed (US 55).

        A GET is navigation, never a decision about a sale in progress: the
        cart's Client, lines and idempotency key must come out of the three
        trips value for value, and the confirmation that follows must still
        register that very sale, once. Session state first - so a cart
        dropped by any of the three GETs fails on the spot - then behavior,
        so a cart subtly emptied or re-keyed would fail here too.
        """
        setup = arm_sale_cart()
        armed = dict(setup.cart)

        setup.http.get(reverse("sales:create"))
        setup.http.get(reverse("sales:create"))
        page = setup.http.get(reverse("sales:create")).content.decode()
        anchor = re.search(r'<a\b[^>]*data-nav-name="sales:create"[^>]*>', page)
        assert anchor is not None, "the shell offers no Nueva venta entry"
        href = re.search(r'href="([^"]+)"', anchor.group(0))
        assert href is not None
        setup.http.get(href.group(1))

        assert setup.session[SESSION_CART_KEY] == armed

        response = setup.confirm()
        sale = Sale.objects.get()

        assert response.status_code == 302
        assert response["Location"] == reverse("sales:created", args=[sale.pk])
        assert Sale.objects.count() == 1


def _enforcing_client(setup: ArmedSaleCart, sale: Sale) -> HttpClient:
    """Return a CSRF-enforcing client holding ``sale``'s recovery reference.

    ``signed_in_as`` (and therefore ``arm_sale_cart``) builds Django's default
    client, which does not enforce CSRF - and enforcement cannot be switched
    on afterwards: ``Client`` hands the flag to its handler in ``__init__``
    and keeps no reference to it, so an attribute assigned later would be
    silently ignored and both CSRF tests below would assert nothing.

    The enforcing client therefore signs the same Vendor in for itself and
    gets the reference the way ``Client.login`` itself writes session state -
    a direct write followed by ``save()``. Planting it is deliberate: these
    two tests are about the reference *surviving* (or not) the endpoint, not
    about how a registration produces it, which ticket 07 already owns.

    Args:
        setup: The armed cart whose Vendor signs in.
        sale: The registered Sale whose reference the session should hold.

    Returns:
        A client that rejects POSTs without a valid CSRF token.
    """
    http = HttpClient(enforce_csrf_checks=True)
    assert http.login(email=setup.user.email, password=DEFAULT_PASSWORD)
    session = http.session
    session[LAST_CONFIRMED_SALE_KEY] = str(sale.pk)
    session.modified = True
    session.save()
    return http


class TestTheActionIsAPostLikeEveryOtherWrite:
    """The endpoint takes the CSRF protection every other POST takes."""

    def test_post_without_the_csrf_token_is_forbidden(self) -> None:
        """The middleware answers before the view runs, so nothing is touched."""
        setup = arm_sale_cart()
        setup.confirm()
        http = _enforcing_client(setup, Sale.objects.get())

        response = http.post(reverse("sales:new_sale"))

        assert response.status_code == 403
        assert LAST_CONFIRMED_SALE_KEY in http.session

    def test_post_with_the_token_the_form_carries_succeeds(self) -> None:
        """The token rendered into the action is the one the view accepts."""
        setup = arm_sale_cart()
        setup.confirm()
        sale = Sale.objects.get()
        http = _enforcing_client(setup, sale)
        body = screen_markup(http.get(reverse("sales:created", args=[sale.pk])))
        token = re.search(
            r'name="csrfmiddlewaretoken" value="([^"]+)"', _actions_row(body)
        )
        assert token is not None

        response = http.post(
            _new_sale_form_action(body),
            {"csrfmiddlewaretoken": token.group(1)},
        )

        assert response.status_code == 302
        assert LAST_CONFIRMED_SALE_KEY not in http.session


class TestTheActionKeepsTheFlowGate:
    """The endpoint inherits the registration flow's permission (US 81-82)."""

    def test_an_administrator_without_sales_create_is_refused(self) -> None:
        """The endpoint grants nothing the flow itself would not grant.

        ``sales.create`` is the one catalog permission the ``Administrador``
        group does not hold - the Administrator reviews Sales, the Vendor
        registers them (US 82) - so this POST has to answer 403 at the same
        gate ``sales:create`` takes: one decorator, no new codename, no side
        door into the flow (spec.md, "Permissions unchanged").
        """
        http = signed_in_as(cast(User, AdministratorFactory()))

        response = http.post(reverse("sales:new_sale"))

        assert response.status_code == 403
