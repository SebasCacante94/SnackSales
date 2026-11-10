"""Tests for the export dialog's integration into the Administrator's sales list.

Mostly markup-only, with two deliberate exceptions: one end-to-end POST proves
the dialog's field names are the ones the endpoint actually reads, and a set of
form-level tests pins both the export form's deviations from the list form and
the date rules the two deliberately *share* (no date after today, no range that
runs backwards - one implementation in ``SalesFilterForm``).

Everything else asserts on rendered markup. That is the same boundary ADR 0009
draws for the confirmation dialog - these components claim no browser-tested JS
behavior - so Alpine's own logic (``canSubmit``, the double-submit guard, the
trap) is not simulated. What *is* pinned is the contract the markup has to keep:
which trigger exists, where the dialog sits, what it posts, and what it names.

The export dialog repeats the confirmation dialog's trap problem, so trigger
presence goes through ``tests.markup.export_trigger_count``: the dialog's own
document-level click handler queries ``[data-export-open]``, which makes the
bare substring meaningless in exactly the way ``data-confirm-open`` is.
"""

from __future__ import annotations

import re
from datetime import timedelta
from typing import cast

import pytest
from django.contrib.auth.models import Group, Permission
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.permissions import ADMINISTRATOR_GROUP_NAME, has_permission
from apps.accounts.tests.factories import (
    AdminFactory,
    AdministratorFactory,
    VendorFactory,
)
from apps.customers.tests.factories import ClientFactory
from apps.sales.forms import (
    FUTURE_DATE_ERROR,
    INVERTED_RANGE_ERROR,
    SalesExportForm,
    SalesFilterForm,
)
from apps.sales.tests.factories import SaleFactory
from tests.markup import export_trigger_count, page_body

pytestmark = pytest.mark.django_db

LIST_URL = reverse("sales:admin_sales_list")
EXPORT_URL = reverse("sales:export")
MODAL_ID = 'id="export-modal"'


def render_list(user: User, query: str = "") -> str:
    """Return the sales list markup for ``user``, optionally with a GET query."""
    http = Client()
    http.force_login(user)
    response = http.get(f"{LIST_URL}?{query}")
    assert response.status_code == 200
    return response.content.decode()


def export_dialog(markup: str) -> str:
    """Return only the export dialog's markup from the rendered sales page."""
    start = markup.find(MODAL_ID)
    assert start != -1, "the export dialog is not rendered on this page"
    opening = markup.rfind("<div", 0, start)
    assert opening != -1, "the export dialog opening tag is not rendered"
    depth = 0
    for tag in re.finditer(r"</?div\b[^>]*>", markup[opening:]):
        if tag.group().startswith("</"):
            depth -= 1
            if depth == 0:
                return markup[start : opening + tag.end()]
        else:
            depth += 1
    raise AssertionError("the export dialog is not closed before the page ends")


def scope_summary(markup: str) -> str:
    """Return the list's statement of what the export would contain."""
    body = page_body(markup)
    start = body.find("Se exportarán")
    assert start != -1, "the list does not state the scope of the export"
    return body[start : body.find("</span>", body.find("</span>", start) + 1)]


def format_choice_names(markup: str) -> dict[str, str]:
    """Return the text each format radio is *shown* with, keyed by its value.

    Reading the wrapping label's own text is the only assertion that can see a
    choice rendered without a name. The input's ``value`` and ``checked`` come
    from the tag alone and stayed correct while the label rendered as an empty
    string, so a test that only inspects the tag cannot tell the two states
    apart - which is how two unlabelled circles reached a review.
    """
    labels: dict[str, str] = {}
    for _, input_attrs, body in _format_labels(export_dialog(markup)):
        labels[_attr(input_attrs, "value")] = re.sub(r"<[^>]+>", "", body).strip()
    return labels


def _format_labels(dialog: str) -> list[tuple[str, str, str]]:
    """Return ``(label attrs, input attrs, label text)`` per format radio.

    Attribute order inside the tag is deliberately not assumed; only that the
    input comes first inside the label that wraps it.
    """
    return [
        (label_attrs, input_attrs, re.sub(r"<[^>]+>", "", body).strip())
        for label_attrs, input_attrs, body in re.findall(
            r"<label([^>]*)>\s*<input([^>]*\bname=\"format\"[^>]*)>(.*?)</label>",
            dialog,
            re.DOTALL,
        )
    ]


def _attr(attrs: str, name: str) -> str:
    """Return one attribute's value out of a raw tag's attribute string.

    The lookbehind keeps ``min`` from matching inside ``:min`` - the Alpine
    binding of the same name - so "has no ``min``" and "has ``:min``" are
    distinguishable instead of both reading the one attribute that is present.
    """
    match = re.search(rf'(?<![:\w-]){re.escape(name)}="([^"]*)"', attrs)
    assert match is not None, f"no {name} attribute in {attrs!r}"
    return match.group(1)


def list_filter_form(markup: str) -> str:
    """Return the list's own GET form, never the export dialog's POST form.

    Both live on this page and both carry ``date_from``/``date_to`` inputs, so
    an assertion over the whole page would pass against the dialog's inputs
    while the filter had none - which is the drift these parity tests exist to
    catch. The opening tag is matched by its ``method``, not by position,
    because ``x-data``'s own ``>`` (the comparison in ``rangeInverted``) sits
    inside the tag.
    """
    opening = re.search(r"<form\b(?=[^>]*\bmethod=\"get\")", markup)
    assert opening is not None, "the list filter form is not rendered on this page"
    end = markup.find("</form>", opening.end())
    assert end != -1, "the list filter form is never closed"
    return markup[opening.start() : end + len("</form>")]


def date_input(form_markup: str, name: str) -> str:
    """Return the raw tag of the date input called ``name`` within ``form_markup``."""
    match = re.search(rf"<input\b[^>]*\bname=\"{name}\"[^>]*>", form_markup)
    assert match is not None, f"no input named {name}"
    return match.group(0)


def _errors_of(form: SalesFilterForm) -> dict[str, list[str]]:
    """Return a form's errors as plain data, so two forms compare as data.

    Keying by field and materialising each error list is what makes a failure
    say *which* field the two forms disagreed about, instead of dumping two
    ``ErrorList`` reprs.
    """
    form.is_valid()
    return {field: list(errors) for field, errors in form.errors.items()}


def administrator_with(*codenames: str) -> User:
    """Return a non-superuser Administrator holding exactly ``codenames``."""
    admin = cast(User, AdminFactory(is_superuser=False))
    admin.groups.clear()
    admin.user_permissions.add(*Permission.objects.filter(codename__in=codenames))
    return admin


class TestExportTriggerIsPermissionGated:
    """The button appears with ``sales.export`` and not without it."""

    def test_trigger_should_appear_for_a_sales_export_holder(self) -> None:
        assert export_trigger_count(render_list(AdministratorFactory())) == 1

    def test_a_vendor_cannot_reach_the_export_surface(self) -> None:
        """A Vendor has no ``sales.view_all``, so the list refuses them.

        The export dialog lives on the Administrator's all-sales list. A
        Vendor cannot open that screen at all, which makes the trigger
        unreachable for them regardless of ``sales.export``.
        """
        vendor = VendorFactory()
        assert not has_permission(vendor, "sales.export")

        http = Client()
        http.force_login(vendor)
        response = http.get(LIST_URL)

        assert response.status_code == 403

    def test_trigger_should_not_appear_for_a_view_only_administrator(self) -> None:
        """``sales.view_all`` is not ``sales.export``, even on an Administrator."""
        admin = administrator_with("sales.view_all")

        assert has_permission(admin, "sales.view_all")
        assert not has_permission(admin, "sales.export")
        assert export_trigger_count(render_list(admin)) == 0

    def test_trigger_should_appear_for_a_non_superuser_administrator(self) -> None:
        """The real production path: catalog permissions via the seed group."""
        admin = cast(User, AdminFactory(is_superuser=False))
        admin.groups.add(Group.objects.get(name=ADMINISTRATOR_GROUP_NAME))

        assert has_permission(admin, "sales.export")
        assert export_trigger_count(render_list(admin)) == 1
        assert MODAL_ID in render_list(admin)


class TestExportTriggerContract:
    """The whole trigger contract travels as data attributes."""

    def test_trigger_should_carry_a_title(self) -> None:
        assert "data-export-title=" in render_list(AdministratorFactory())

    def test_trigger_should_preselect_csv(self) -> None:
        """CSV is the documented default: the most universal reader."""
        assert 'data-export-default-format="csv"' in render_list(AdministratorFactory())

    def test_trigger_should_not_carry_the_endpoint(self) -> None:
        """The dialog's form posts to ``sales:export`` itself.

        A URL on the trigger would be a second source of truth that could point
        the dialog somewhere else - or nowhere, posting it to the list.
        """
        assert "data-export-url" not in render_list(AdministratorFactory())


class TestExportDialogPlacement:
    """One dialog per page, inside the content HTMX replaces with the screen."""

    def test_dialog_should_render_once(self) -> None:
        """Two copies would open two dialogs stacked from a single click."""
        assert render_list(AdministratorFactory()).count(MODAL_ID) == 1

    def test_dialog_should_not_render_without_the_permission(self) -> None:
        """Gated on the dialog, not only the trigger: nothing to open."""
        assert MODAL_ID not in render_list(administrator_with("sales.view_all"))

    def test_dialog_should_travel_with_main_content_on_boosted_navigation(self) -> None:
        """Entering the screen through HTMX must initialize its Alpine dialog.

        The shell replaces only ``#main-content``. Keeping this screen-specific
        dialog inside that region ensures it is present both after a full load
        and after a boosted navigation.
        """
        markup = render_list(AdministratorFactory())
        assert MODAL_ID in markup
        assert MODAL_ID in page_body(markup)

    def test_the_shell_should_not_include_the_dialog(self) -> None:
        """The sales screen owns its dialog and other screens do not pay for it.

        The dialog is rendered in the swapped sales content, not by the shell.
        """
        from pathlib import Path

        base = Path("templates/base.html").read_text(encoding="utf-8")
        assert '{% include "components/export_modal.html" %}' not in base
        # The confirmation dialog is still included by the shell, untouched.
        assert '{% include "components/status_modal.html" %}' in base

    def test_the_shell_should_not_have_grown_a_second_confirmation_dialog(self) -> None:
        """The eleven existing triggers are untouched by this feature."""
        from pathlib import Path

        status = Path("templates/components/status_modal.html").read_text(
            encoding="utf-8"
        )
        assert "data-export-" not in status


class TestExportDialogAccessibility:
    """The same standard the confirmation dialog holds itself to (ADR 0009)."""

    def test_dialog_should_declare_its_modal_semantics(self) -> None:
        dialog = export_dialog(render_list(AdministratorFactory()))
        assert 'role="dialog"' in dialog
        assert 'aria-modal="true"' in dialog
        assert 'aria-labelledby="export-modal-title"' in dialog

    def test_dialog_should_trap_focus(self) -> None:
        """Tab stays inside, the page behind is inert and stops scrolling."""
        dialog = export_dialog(render_list(AdministratorFactory()))
        assert 'x-trap.inert.noscroll.noautofocus="open"' in dialog

    def test_exactly_one_focus_trap_should_be_declared(self) -> None:
        """A second trap would restore focus to whatever was focused at *its*
        activation instead of the trigger."""
        dialog = export_dialog(render_list(AdministratorFactory()))
        assert dialog.count("x-trap") == 1

    def test_dialog_should_close_on_escape_and_backdrop(self) -> None:
        dialog = export_dialog(render_list(AdministratorFactory()))
        assert '@keydown.escape.window="open = false"' in dialog
        assert '@click="close()"' in dialog

    def test_dialog_should_not_use_a_native_confirm(self) -> None:
        """``hx-confirm`` and ``window.confirm`` are banned everywhere."""
        dialog = export_dialog(render_list(AdministratorFactory()))
        assert "hx-confirm" not in dialog
        assert "window.confirm" not in dialog

    def test_dialog_should_not_reuse_the_confirmation_contract(self) -> None:
        """A separate component, so the shared dialog's triggers are unaffected."""
        dialog = export_dialog(render_list(AdministratorFactory()))
        assert "data-confirm-" not in dialog


class TestExportDialogDateBounds:
    """The date fields' own bounds: today as the ceiling, the start as the floor.

    These are ``min``/``max`` on ``<input type="date">``, so the mini-calendar
    refuses the impossible day before the form is submitted. That is a UX layer
    and the tests say so: the server rules in ``SalesExportForm`` (both bounds
    required, no inverted range) are what a crafted POST still meets.
    """

    def test_both_dates_should_refuse_the_future(self) -> None:
        """Neither bound may be set after today: a sale cannot exist yet.

        Asserted against ``timezone.localdate`` rather than a literal, because
        the business runs on ``America/Bogota`` while the test host may not: a
        server on another clock must not shift what the picker offers.
        """
        dialog = export_dialog(render_list(AdministratorFactory()))
        today = timezone.localdate().isoformat()
        capped = re.findall(r'<input[^>]*name="date_\w+"[^>]*>', dialog)
        assert len(capped) == 2
        for tag in capped:
            assert f'max="{today}"' in tag

    def test_the_end_date_should_take_the_start_date_as_its_minimum(self) -> None:
        """The end field's floor follows the start field, live.

        Bound with ``:min`` (not ``min``) because the start is editable: a
        static ``min`` would be rendered once and never move, which is exactly
        the "value that looks valid but is not" case.
        """
        dialog = export_dialog(render_list(AdministratorFactory()))
        end_field = re.search(r'<input[^>]*name="date_to"[^>]*>', dialog)
        start_field = re.search(r'<input[^>]*name="date_from"[^>]*>', dialog)
        assert end_field is not None
        assert start_field is not None
        assert ':min="dateFrom"' in end_field.group()
        # The start has no floor of its own: it is bounded by today alone.
        assert ":min=" not in start_field.group()

    def test_an_impossible_range_should_mark_both_fields_invalid(self) -> None:
        """A filled-but-impossible value must not read as a usable one.

        Raising the start above a chosen end leaves that end in the field, and
        deleting what someone typed is worse than refusing it - so the range is
        reported instead. This pins that the two fields are *marked*, not just
        that a message exists: the note below them is what the Administrator
        reads, and a filled field with a normal border contradicts it.
        """
        dialog = export_dialog(render_list(AdministratorFactory()))
        for name in ("date_from", "date_to"):
            tag = re.search(rf'<input[^>]*name="{name}"[^>]*>', dialog)
            assert tag is not None
            field = tag.group()
            assert ":aria-invalid=\"rangeInverted ? 'true' : 'false'\"" in field
            assert "aria-invalid:border-red-500" in field


class TestExportDialogForm:
    """The dialog forwards the endpoint's own field names."""

    def test_form_should_post_natively_to_the_export_endpoint(self) -> None:
        """A native form with hx-boost off: the response is a file, not markup."""
        dialog = export_dialog(render_list(AdministratorFactory()))
        assert 'method="post"' in dialog
        assert 'hx-boost="false"' in dialog
        assert f'action="{EXPORT_URL}"' in dialog

    def test_form_should_send_exactly_the_names_the_endpoint_reads(self) -> None:
        """Derived from the form, not hardcoded.

        Renaming a filter on the form must break this test rather than silently
        post a field nobody reads - the point of subclassing instead of copying.
        """
        dialog = export_dialog(render_list(AdministratorFactory()))
        names = set(re.findall(r'\bname="([a-z_]+)"', dialog)) - {"csrfmiddlewaretoken"}
        assert names == set(SalesExportForm().fields)

    def test_field_ids_should_not_collide_with_the_list_filter(self) -> None:
        """Two elements sharing an id breaks every label pointing at it."""
        markup = render_list(AdministratorFactory())
        assert 'id="id_export_date_from"' in markup
        assert 'id="id_export_date_to"' in markup
        # The list's own filter still owns the unprefixed ids.
        assert 'id="id_date_from"' in page_body(markup)

    def test_dialog_should_offer_both_formats_with_csv_checked(self) -> None:
        """Both formats are offered, and the default one is preselected."""
        dialog = export_dialog(render_list(AdministratorFactory()))
        tags = re.findall(r'<input[^>]*name="format"[^>]*>', dialog)
        assert len(tags) == 2

        by_value = {
            value: tag for tag in tags for value in re.findall(r'value="(\w+)"', tag)
        }
        assert set(by_value) == {"csv", "xlsx"}
        assert "checked" in by_value["csv"]
        assert "checked" not in by_value["xlsx"]

    def test_each_format_should_be_shown_with_its_name(self) -> None:
        """A radio the user cannot read the name of cannot be chosen on purpose.

        Asserted against ``FORMAT_CHOICES`` rather than a literal, so a format
        added to the vocabulary cannot ship without a name next to it either.
        """
        names = format_choice_names(render_list(AdministratorFactory()))
        assert names == dict(SalesExportForm.FORMAT_CHOICES)

    def test_each_format_label_should_point_at_its_radio(self) -> None:
        """The visible name and the control it names are the same choice."""
        markup = render_list(AdministratorFactory())
        dialog = export_dialog(markup)
        # Each label's own ``for`` target must be the id of the input it wraps.
        # Django 6 drops a ``%s``-less ``auto_id`` prefix on subwidgets, so
        # these ids are ``format_0``/``format_1``; the invariant is the pairing,
        # not that spelling.
        paired = _format_labels(dialog)
        targets = [_attr(label_attrs, "for") for label_attrs, _, _ in paired]
        identifiers = [_attr(input_attrs, "id") for _, input_attrs, _ in paired]
        assert targets == identifiers
        assert all(identifiers)
        # Ids the list filter does not also own, so no label aims at two controls.
        for identifier in identifiers:
            assert markup.count(f'id="{identifier}"') == 1

    def test_download_should_not_be_disabled_without_javascript(self) -> None:
        """The range rule is enforced server-side; JS only short-circuits it.

        A ``disabled`` attribute baked into the template would leave the button
        permanently dead without JS, so the gate has to live in ``:disabled``.
        The attribute test must not match ``:disabled`` (Alpine's binding) or
        ``disabled:opacity-50`` (Tailwind's variant), hence the boundary.
        """
        dialog = export_dialog(render_list(AdministratorFactory()))
        submit_button = re.search(r'<button[^>]*type="submit"[^>]*>', dialog)
        assert submit_button is not None
        assert ':disabled="!canSubmit"' in submit_button.group()
        assert not re.search(r"""[\s'"]disabled(?=[\s=>])""", submit_button.group())

    def test_download_should_be_gated_on_the_range(self) -> None:
        """An empty or reversed range must not be submittable.

        A disabled button cannot explain itself, so both conditions also appear
        as visible notes in the dialog; this pins the gate itself. The two
        conditions are asserted as source text because ADR 0009 claims no
        browser-tested JS for these dialogs - there is no JS test here, only the
        wiring a reader can check.
        """
        dialog = export_dialog(render_list(AdministratorFactory()))
        assert "get canSubmit()" in dialog
        assert "this.hasDates && !this.rangeInverted && !this.submitting" in dialog

    def test_dialog_should_guard_against_a_double_submit(self) -> None:
        """A long export plus an impatient second click means two downloads."""
        dialog = export_dialog(render_list(AdministratorFactory()))
        assert "submitting = true" in dialog
        assert "!this.submitting" in dialog

    def test_dialog_should_report_a_missing_range_without_being_clicked(self) -> None:
        """The note is visible from the start, not only after a refused click.

        A disabled button fires no event, so a complaint gated on an attempt
        would be unreachable for the very case the ticket asks about.
        """
        dialog = export_dialog(render_list(AdministratorFactory()))
        assert 'x-show="!hasDates"' in dialog
        assert "Indica la fecha inicial y la final: el rango es obligatorio." in dialog

    def test_dialog_should_report_an_inverted_range(self) -> None:
        dialog = export_dialog(render_list(AdministratorFactory()))
        assert 'x-show="rangeInverted"' in dialog
        assert INVERTED_RANGE_ERROR in dialog

    def test_the_inverted_range_message_should_match_the_forms(self) -> None:
        """One wording, so the dialog and the 400 cannot disagree.

        The template cannot import the constant, so the equality is enforced
        here instead of being left to a careful copy.
        """
        form = SalesExportForm({"date_from": "2026-03-31", "date_to": "2026-03-01"})
        assert not form.is_valid()
        assert form.errors["date_from"] == [INVERTED_RANGE_ERROR]

    def test_dialog_should_close_on_a_valid_submission(self) -> None:
        """The dialog closes and the browser handles the download."""
        dialog = export_dialog(render_list(AdministratorFactory()))
        assert "requestSubmit() {" in dialog
        assert "if (!this.canSubmit) return false;" in dialog
        assert "this.submitting = true;" in dialog
        assert "this.close();" in dialog
        assert '@submit="if (!requestSubmit()) { $event.preventDefault(); }"' in dialog

    def test_dialog_should_not_promise_a_count_it_cannot_keep(self) -> None:
        """The dialog can change the filter, so it states the rule, not numbers.

        The concrete totals live next to the Export button on the list, where
        they describe the filter actually on screen.
        """
        dialog = export_dialog(render_list(AdministratorFactory()))
        assert "Se exportarán" not in dialog
        assert "totals." not in dialog


class TestExportFiltersArePrefilled:
    """Opening the dialog exports what is already on screen."""

    def test_active_client_filter_should_be_preselected(self) -> None:
        """ "Export what I am looking at" is the default use case."""
        client = ClientFactory()

        dialog = export_dialog(
            render_list(AdministratorFactory(), f"client={client.pk}")
        )
        assert f'value="{client.pk}"' in dialog

    def test_active_date_range_should_be_preselected(self) -> None:
        dialog = export_dialog(
            render_list(
                AdministratorFactory(), "date_from=2026-02-01&date_to=2026-02-28"
            )
        )
        assert 'value="2026-02-01"' in dialog
        assert 'value="2026-02-28"' in dialog

    def test_no_active_filter_should_leave_the_dates_empty(self) -> None:
        """No dates means no range chosen yet, which is what keeps the button off."""
        dialog = export_dialog(render_list(AdministratorFactory()))
        assert 'value=""' in dialog


class TestExportScopeMatchesTheList:
    """The numbers next to the button come from the list's own aggregates."""

    def test_scope_should_count_the_sales_the_export_will_contain(self) -> None:
        SaleFactory(total=125000)

        summary = scope_summary(render_list(AdministratorFactory()))

        assert "1</span>" in summary
        # The ``money`` filter is the sales flow's money convention, also used
        # by the list's own totals block; the point here is that it is the
        # *filtered* aggregate, not a separate number.
        assert "$ 125.000" in summary

    def test_scope_should_follow_the_active_filter(self) -> None:
        """A range that excludes the sale must show an empty export, not all of it."""
        SaleFactory(total=125000)

        summary = scope_summary(
            render_list(
                AdministratorFactory(), "date_from=1999-01-01&date_to=1999-12-31"
            )
        )

        assert "0</span>" in summary
        assert "125000" not in summary

    def test_scope_should_sit_next_to_the_export_button(self) -> None:
        """The ticket puts the scope beside the trigger, in the list."""
        body = page_body(render_list(AdministratorFactory()))
        assert body.index("Se exportarán") < body.index("data-export-open")


class TestExportSubmissionFromTheDialog:
    """Markup and endpoint agree on the field names - by construction.

    The payload is read out of the rendered dialog rather than typed out here,
    so this cannot drift into a restatement of the form's own test: if a filter
    is renamed, the dialog changes and so does the submission.
    """

    def test_the_dialogs_own_field_names_should_download_the_file(self) -> None:
        dialog = export_dialog(render_list(AdministratorFactory()))
        payload = {
            "date_from": "2026-02-01",
            "date_to": "2026-02-28",
            "format": "csv",
            "client": "",
            "vendor": "",
            "status": "",
        }
        assert set(payload) <= set(re.findall(r'\bname="([a-z_]+)"', dialog))

        http = Client()
        http.force_login(AdministratorFactory())
        response = http.post(EXPORT_URL, payload)

        assert response.status_code == 200
        assert response["Content-Disposition"].startswith("attachment")
        assert response["Content-Type"].startswith("text/csv")

    def test_a_submission_without_the_permission_should_return_403(self) -> None:
        """The trigger's absence is not the control; the endpoint's guard is.

        Same guarantee as ``test_export_view.py`` covers, asserted here because
        the dialog's own trigger is gated on the permission and the two are the
        two halves of the ticket's requirement.
        """
        vendor = VendorFactory()
        assert not has_permission(vendor, "sales.export")

        http = Client()
        http.force_login(vendor)
        response = http.post(
            EXPORT_URL,
            {"date_from": "2026-02-01", "date_to": "2026-02-28", "format": "csv"},
        )

        assert response.status_code == 403


class TestExportFormDeviationsFromTheList:
    """The two rules the export inverts, and only those two."""

    def test_both_dates_should_be_required(self) -> None:
        """An unbounded export is the accident the export exists to prevent."""
        form = SalesExportForm()
        assert form.fields["date_from"].required
        assert form.fields["date_to"].required

    def test_the_list_filter_should_still_allow_an_open_range(self) -> None:
        """The export's rule must not leak into browsing."""
        form = SalesFilterForm()
        assert not form.fields["date_from"].required
        assert not form.fields["date_to"].required

    def test_inverted_range_should_error_on_the_field_to_fix(self) -> None:
        form = SalesExportForm({"date_from": "2026-03-31", "date_to": "2026-03-01"})
        assert not form.is_valid()
        assert "date_from" in form.errors

    def test_same_day_range_should_be_valid(self) -> None:
        form = SalesExportForm({"date_from": "2026-03-01", "date_to": "2026-03-01"})
        assert form.is_valid(), form.errors

    def test_format_should_default_to_csv(self) -> None:
        form = SalesExportForm()
        assert form.fields["format"].initial == "csv"

    def test_a_missing_format_should_resolve_to_csv(self) -> None:
        """The default is a fact of the request, not of a checked radio.

        ``ChoiceField.initial`` never reaches a *bound* form, which is why the
        default is seeded through ``initial`` and normalized in ``clean``.
        """
        form = SalesExportForm({"date_from": "2026-03-01", "date_to": "2026-03-02"})
        assert form.is_valid(), form.errors
        assert form.cleaned_data["format"] == "csv"

    def test_a_bound_form_without_a_format_should_validate_to_csv(self) -> None:
        """The endpoint's instance resolves the gap the way the dialog shows it.

        A *bound* form cannot render the default - ``BoundField.value()`` uses
        the submitted data, never ``initial`` - so this is the ``clean`` half of
        the default, and the dialog's checked radio is the other half.
        """
        form = SalesExportForm({"date_from": "2026-03-01", "date_to": "2026-03-02"})
        assert form.is_valid(), form.errors
        assert form.cleaned_data["format"] == "csv"

    def test_the_dialogs_own_instance_should_render_csv_checked(self) -> None:
        """The dialog's form is unbound, so ``initial`` does reach the radio."""
        form = SalesExportForm(initial={"date_from": "2026-03-01"})
        checked = [
            widget.data["value"]
            for widget in form["format"].subwidgets
            if widget.data["selected"]
        ]
        assert checked == ["csv"]

    def test_an_omitted_format_should_render_csv_checked(self) -> None:
        """Same for the plain unbound instance the list view builds."""
        checked = [
            widget.data["value"]
            for widget in SalesExportForm()["format"].subwidgets
            if widget.data["selected"]
        ]
        assert checked == ["csv"]

    def test_unknown_format_should_be_rejected(self) -> None:
        form = SalesExportForm(
            {"date_from": "2026-03-01", "date_to": "2026-03-02", "format": "pdf"}
        )
        assert not form.is_valid()
        assert "format" in form.errors

    def test_a_submitted_xlsx_should_be_kept(self) -> None:
        """The default only fills the gap; it must not overwrite a choice."""
        form = SalesExportForm(
            {"date_from": "2026-03-01", "date_to": "2026-03-02", "format": "xlsx"}
        )
        assert form.is_valid(), form.errors
        assert form.cleaned_data["format"] == "xlsx"

    def test_an_empty_format_should_fall_back_to_csv(self) -> None:
        """Not an error: a radio group that submitted nothing chose nothing.

        A browser always posts one of the two, so this only covers a hand-made
        request; resolving it to the default is friendlier than a 400 and cannot
        hide a real mistake, since the alternative values are rejected.
        """
        form = SalesExportForm(
            {"date_from": "2026-03-01", "date_to": "2026-03-02", "format": ""}
        )
        assert form.is_valid(), form.errors
        assert form.cleaned_data["format"] == "csv"

    def test_should_inherit_every_list_filter_and_add_only_the_format(self) -> None:
        """Inheritance is what makes screen/file drift impossible."""
        list_fields = set(SalesFilterForm().fields)
        export_fields = set(SalesExportForm().fields)
        assert list_fields <= export_fields
        assert export_fields - list_fields == {"format"}

    def test_should_keep_the_inherited_labels(self) -> None:
        """The dialog reads its labels off the form, so they must be present."""
        form = SalesExportForm()
        for name in ("date_from", "date_to", "client", "vendor", "status"):
            assert form.fields[name].label

    def test_required_dates_should_not_leak_back_into_the_list_form(self) -> None:
        """``__init__`` mutates per-instance field copies, not the class."""
        SalesExportForm({"date_from": "2026-03-01", "date_to": "2026-03-02"})
        assert not SalesFilterForm().fields["date_from"].required
        assert (
            not SalesFilterForm({"date_from": "2026-03-01", "date_to": "2026-03-02"})
            .fields["date_from"]
            .required
        )


class TestListFilterBoundsMatchTheExportDialog:
    """The list's picker carries the same bounds the dialog's inputs carry.

    Both surfaces state one rule - a sale cannot exist in the future, and a
    range cannot run backwards - so both must offer the same picker and gate
    the same way. The dialog renders its inputs by hand; the list renders the
    widget, which is why the bounds are asserted on the widget's own tag.
    """

    def test_both_date_inputs_should_refuse_the_future(self) -> None:
        form_markup = list_filter_form(render_list(AdministratorFactory()))
        today = timezone.localdate().isoformat()
        for name in ("date_from", "date_to"):
            assert _attr(date_input(form_markup, name), "max") == today

    def test_the_end_date_should_take_the_start_date_as_its_minimum(self) -> None:
        """The same live lower bound the dialog states by hand.

        On the list it rides on the widget, because the widget is the only date
        input this screen owns. ``min=""`` - an open start - is no bound at all,
        which is what keeps the list's open-ended range a legal filter.
        """
        form_markup = list_filter_form(render_list(AdministratorFactory()))
        assert _attr(date_input(form_markup, "date_to"), ":min") == "dateFrom"

    def test_the_start_date_should_carry_no_lower_bound(self) -> None:
        """Only the end follows the start; nothing sits before the range."""
        form_markup = list_filter_form(render_list(AdministratorFactory()))
        assert re.search(r'min="', date_input(form_markup, "date_from")) is None

    def test_the_filter_button_should_be_gated_on_the_range(self) -> None:
        """What the dialog's ``canSubmit`` does, in the list's own words.

        Markup only: this file claims no browser-tested JS, so the gate is
        pinned as the contract the template must keep, not as Alpine behavior.
        """
        form_markup = list_filter_form(render_list(AdministratorFactory()))
        assert 'x-init="syncDates()"' in form_markup
        assert ':disabled="!canFilter"' in form_markup

    def test_the_list_should_state_the_rule_in_the_dialogs_words(self) -> None:
        """One rule, one sentence: the same string, never a paraphrase."""
        markup = render_list(AdministratorFactory())
        assert list_filter_form(markup).count(INVERTED_RANGE_ERROR) == 1
        assert export_dialog(markup).count(INVERTED_RANGE_ERROR) == 1


class TestSalesDateRulesAreShared:
    """Both forms validate identically because only one of them implements it.

    ``SalesExportForm`` is a specialization (both bounds required, plus the
    format), not a fork: the date rules are inherited from ``SalesFilterForm``.
    These tests fail the moment somebody re-implements them in the subclass -
    which is exactly how a screen and a file drift apart.
    """

    @pytest.mark.parametrize(
        "form_class", [SalesFilterForm, SalesExportForm], ids=["list", "export"]
    )
    def test_a_date_after_today_should_be_refused_on_both_forms(
        self, form_class: type[SalesFilterForm]
    ) -> None:
        yesterday = timezone.localdate() - timedelta(days=1)
        tomorrow = timezone.localdate() + timedelta(days=1)
        form = form_class(
            {"date_from": yesterday.isoformat(), "date_to": tomorrow.isoformat()}
        )

        assert not form.is_valid()
        assert list(form.errors["date_to"]) == [FUTURE_DATE_ERROR]

    @pytest.mark.parametrize(
        "form_class", [SalesFilterForm, SalesExportForm], ids=["list", "export"]
    )
    def test_a_future_start_should_be_refused_on_both_forms(
        self, form_class: type[SalesFilterForm]
    ) -> None:
        tomorrow = timezone.localdate() + timedelta(days=1)
        day_after = timezone.localdate() + timedelta(days=2)
        form = form_class(
            {"date_from": tomorrow.isoformat(), "date_to": day_after.isoformat()}
        )

        assert not form.is_valid()
        assert list(form.errors["date_from"]) == [FUTURE_DATE_ERROR]
        assert list(form.errors["date_to"]) == [FUTURE_DATE_ERROR]

    def test_the_two_forms_should_report_the_same_problems(self) -> None:
        """Same payload, same errors - the export cannot develop its own opinion.

        The payloads deliberately carry both dates: ``SalesExportForm`` makes
        them mandatory, so a missing bound would differ for that reason alone
        and hide any real divergence in the shared rules.
        """
        yesterday = timezone.localdate() - timedelta(days=1)
        tomorrow = timezone.localdate() + timedelta(days=1)
        day_after = timezone.localdate() + timedelta(days=2)
        payloads: list[dict[str, str]] = [
            {"date_from": yesterday.isoformat(), "date_to": yesterday.isoformat()},
            {"date_from": yesterday.isoformat(), "date_to": tomorrow.isoformat()},
            {"date_from": tomorrow.isoformat(), "date_to": yesterday.isoformat()},
            {"date_from": tomorrow.isoformat(), "date_to": day_after.isoformat()},
            {"date_from": day_after.isoformat(), "date_to": tomorrow.isoformat()},
        ]

        for payload in payloads:
            list_errors = _errors_of(SalesFilterForm(payload))
            export_errors = _errors_of(SalesExportForm(payload))
            assert list_errors == export_errors, payload

    def test_today_should_be_accepted_by_both_forms(self) -> None:
        """The ceiling is inclusive: a range ending today is the normal request."""
        today = timezone.localdate().isoformat()
        payload = {"date_from": today, "date_to": today}
        assert SalesFilterForm(payload).is_valid(), SalesFilterForm(payload).errors
        assert SalesExportForm(payload).is_valid(), SalesExportForm(payload).errors

    def test_an_open_range_should_still_validate_on_the_list(self) -> None:
        """The shared rules must not drag the list into the export's bounds."""
        today = timezone.localdate().isoformat()
        assert SalesFilterForm({"date_from": "", "date_to": today}).is_valid()


class TestListFilterRefusesImpossibleRanges:
    """The list reports, against the field, what it also refuses in the picker.

    The GET is crafted, so nothing here depends on Alpine: the server is the
    authority for both rules, and the picker's bounds are the convenience in
    front of it.
    """

    def test_a_future_date_should_be_reported_against_both_fields(self) -> None:
        tomorrow = (timezone.localdate() + timedelta(days=1)).isoformat()
        markup = render_list(
            AdministratorFactory(), f"date_from={tomorrow}&date_to={tomorrow}"
        )

        in_form = list_filter_form(markup)
        assert in_form.count(FUTURE_DATE_ERROR) == 2

    def test_an_inverted_range_should_be_reported_against_the_start(self) -> None:
        today = timezone.localdate().isoformat()
        yesterday = (timezone.localdate() - timedelta(days=1)).isoformat()
        markup = render_list(
            AdministratorFactory(), f"date_from={today}&date_to={yesterday}"
        )

        in_form = list_filter_form(markup)
        # Twice, and only twice: once as the field's own complaint from the
        # server, once as Alpine's live one - which is also how the test knows
        # the two are the same sentence rather than a matching pair of parodies.
        assert in_form.count(INVERTED_RANGE_ERROR) == 2

    def test_a_valid_range_should_show_no_complaint(self) -> None:
        yesterday = (timezone.localdate() - timedelta(days=1)).isoformat()
        today = timezone.localdate().isoformat()
        markup = render_list(
            AdministratorFactory(), f"date_from={yesterday}&date_to={today}"
        )

        in_form = list_filter_form(markup)
        assert in_form.count(FUTURE_DATE_ERROR) == 0
        assert '<p class="text-xs text-red-600"' not in in_form
