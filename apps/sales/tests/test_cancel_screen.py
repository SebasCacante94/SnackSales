"""The cancellation screen contract (ADR 0021, ticket 03).

The cancellation form is a native full-page form: the shell's HTMX boost must
not intercept its POST, because a rejected reason (400) and a stock contention
(409) have to render as full pages with their messages visible. The
Administrator reaches the same view under ``/ventas/`` with administrative
navigation and the way back to the administrative detail, while the Vendor
keeps ``/mis-ventas/``. Both surfaces state that the whole Sale is cancelled,
that controlled units return to stock and that a later quality problem is a
loss.

UIX-112 also gives the screen the shell's wide desktop container: the Sale
summary and the reason form share a row from ``xl``, while mobile and tablet
keep the original single fluid column. UIX-114 strengthens the Note rejection
(announced under the textarea and cleared by the shared controller on input)
and gives the summary's Total the leading weight.
"""

from __future__ import annotations

import re
from typing import cast

import pytest
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import AdministratorFactory, VendorFactory
from apps.sales.tests.sale_setup import registered_sale_for
from tests.markup import (
    active_nav_state,
    anchor_with_attribute,
    control_opening_tag,
    form_opening_tag,
    page_body,
    submit_button_opening_tag,
)
from tests.sessions import screen_markup, signed_in_as

pytestmark = pytest.mark.django_db

#: The facts the cancellation screen must state. The dialog only gives the
#: irreversible consequence and points at the reason step (UIX-111); the
#: screen behind it keeps the whole-Sale scope, the current-generation stock
#: restitution and the later loss path.
CANCEL_SCREEN_COPY_FRAGMENTS = ("venta completa", "existencias", "merma")

#: UIX-111: the dialog is a short consequence, not a second copy of the screen.
CANCEL_DIALOG_BODY = (
    "La venta completa quedará anulada y no se puede deshacer. "
    "En el siguiente paso indicarás el motivo."
)


def _cancel_screen(surface: str) -> tuple[str, str]:
    """Return one cancellation route and its rendered screen markup."""
    sale = registered_sale_for(cast(User, VendorFactory()))
    if surface == "admin":
        actor = cast(User, AdministratorFactory())
        url = reverse("sales:admin_cancel", args=[sale.pk])
    else:
        actor = sale.vendor
        url = reverse("sales:cancel", args=[sale.pk])
    return url, screen_markup(signed_in_as(actor).get(url))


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

        for fragment in CANCEL_SCREEN_COPY_FRAGMENTS:
            assert fragment in body

    @pytest.mark.parametrize("surface", ["vendor", "admin"])
    def test_cancel_dialog_when_rendered_should_be_concise_and_offer_cancel(
        self, surface: str
    ) -> None:
        """UIX-111: the dialog states the consequence and moves to the reason."""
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
        trigger = anchor_with_attribute(body, "data-confirm-open")

        assert f'data-confirm-body="{CANCEL_DIALOG_BODY}"' in trigger
        assert 'data-confirm-label="Continuar"' in trigger
        assert 'data-confirm-cancel="Cancelar"' in trigger
        assert "data-confirm-cancel-url" not in trigger
        # The screen behind the dialog owns the stock/loss explanation.
        assert "merma" not in trigger

    def test_cancel_note_when_rendered_should_use_the_inventory_note_style(
        self,
    ) -> None:
        """UIX-111: padding, neutral border and a visible 500-character quota."""
        vendor = cast(User, VendorFactory())
        sale = registered_sale_for(vendor)

        body = screen_markup(
            signed_in_as(vendor).get(reverse("sales:cancel", args=[sale.pk]))
        )
        note = _textarea_opening_tag(body)

        assert "border-gray-300" in note
        assert "px-3.5" in note
        assert "py-2.5" in note
        assert 'maxlength="500"' in note
        assert 'data-char-counter="500"' in body
        assert ">0</span> / 500 caracteres" in body

    def test_cancel_reason_when_missing_should_announce_the_rejection(self) -> None:
        """The radio group's message gets the same visible, announced treatment."""
        vendor = cast(User, VendorFactory())
        sale = registered_sale_for(vendor)
        url = reverse("sales:cancel", args=[sale.pk])

        response = signed_in_as(vendor).post(url, {"reason": "", "notes": ""})
        body = response.content.decode()
        error = re.search(
            r'<div\b[^>]*\bid="id_reason_error"[^>]*>(.*?)</div>',
            body,
            re.DOTALL,
        )

        assert response.status_code == 400
        assert error is not None, "the reason rejection renders no error block"
        assert 'role="alert"' in error.group(0)
        assert "text-sm font-medium text-red-600" in error.group(1)

    def test_cancel_note_when_other_without_a_note_should_mark_the_field(
        self,
    ) -> None:
        """UIX-114: the rejection is visible, announced and tied to the note."""
        vendor = cast(User, VendorFactory())
        sale = registered_sale_for(vendor)
        url = reverse("sales:cancel", args=[sale.pk])

        response = signed_in_as(vendor).post(url, {"reason": "otro", "notes": "   "})
        body = response.content.decode()
        note = _textarea_opening_tag(body)
        note_id = _textarea_id(note)
        error = re.search(
            rf'<div\b[^>]*\bid="{re.escape(note_id)}_error"[^>]*>(.*?)</div>',
            body,
            re.DOTALL,
        )

        assert response.status_code == 400
        assert 'aria-invalid="true"' in note
        assert f'aria-describedby="{note_id}_helptext {note_id}_error"' in note
        assert error is not None, "the note rejection renders no error block"
        assert "data-field-error" in error.group(0)
        assert f'data-field-for="{note_id}"' in error.group(0)
        assert 'role="alert"' in error.group(0)
        assert "text-sm font-medium text-red-600" in error.group(1)
        assert "Escribe una nota que explique el motivo de la anulación." in body
        assert body.index(f'id="{note_id}_error"') < body.index(
            f'id="{note_id}_helptext"'
        )


class TestCancellationDesktopLayout:
    """UIX-112: the reason screen uses desktop width and keeps mobile fluid."""

    @pytest.mark.parametrize("surface", ["vendor", "admin"])
    def test_cancel_screen_when_rendered_should_use_the_wide_container(
        self, surface: str
    ) -> None:
        """Neither surface keeps the old phone-like centered column."""
        _, body = _cancel_screen(surface)

        assert "max-w-6xl" in body
        assert "mx-auto w-full" in body
        assert "max-w-md" not in body

    def test_cancel_layout_when_rendered_should_stack_on_mobile_and_split_at_xl(
        self,
    ) -> None:
        """The summary becomes a left column only when the screen is wide."""
        url, body = _cancel_screen("admin")

        assert "grid grid-cols-1" in body
        assert "xl:grid-cols-3" in body
        assert "xl:items-start" in body
        assert "Resumen de la venta" in body

        summary = re.search(
            r"<section\b[^>]*\bdata-cancel-summary\b[^>]*>",
            body,
            re.DOTALL,
        )
        assert summary is not None, "the cancellation screen has no summary card"
        assert "xl:col-span-1" in summary.group(0)
        assert "sm:p-6" in summary.group(0)

        form = form_opening_tag(body, url)
        assert "xl:col-span-2" in form
        assert "sm:p-6" in form

    def test_cancel_actions_when_rendered_should_use_natural_width_on_desktop(
        self,
    ) -> None:
        """Buttons stay full-width on mobile and right-align from lg."""
        _, body = _cancel_screen("admin")

        back = control_opening_tag(body, "Volver")
        submit = submit_button_opening_tag(body, label="Anular venta")

        assert "lg:justify-end" in body
        for control in (back, submit):
            assert "flex-1" in control
            assert "lg:flex-none" in control
            assert "lg:px-6" in control


class TestCancellationSummaryHierarchy:
    """UIX-114: the amount is the summary's key figure, not one more row."""

    def test_summary_total_when_rendered_should_be_semibold(self) -> None:
        """The Total label and its value carry the requested weight and colour."""
        _, body = _cancel_screen("admin")

        label = re.search(
            r"<span\b[^>]*\bdata-cancel-total-label(?=[\s>])[^>]*>",
            body,
            re.DOTALL,
        )
        total = re.search(
            r"<span\b[^>]*\bdata-cancel-total(?=[\s>])[^>]*>",
            body,
            re.DOTALL,
        )

        assert label is not None, "the summary renders no emphasized total label"
        assert "font-semibold" in label.group(0)
        assert "text-gray-900" in label.group(0)
        assert total is not None, "the summary renders no emphasized total"
        assert "font-semibold" in total.group(0)
        assert "text-gray-900" in total.group(0)
        assert "tabular-nums" in total.group(0)


def _textarea_opening_tag(markup: str) -> str:
    """Return the cancellation note's opening tag."""
    found = re.search(r'<textarea\b[^>]*\bname="notes"[^>]*>', markup, re.DOTALL)
    assert found is not None, "the cancellation screen has no notes textarea"
    return found.group(0)


def _textarea_id(note_opening_tag: str) -> str:
    """Return the rendered id of the cancellation note."""
    found = re.search(r'\bid="([^"]+)"', note_opening_tag)
    assert found is not None, "the notes textarea has no id"
    return found.group(1)
