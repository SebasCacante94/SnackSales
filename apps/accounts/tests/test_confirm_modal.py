"""Contract tests for the shared confirmation modal component.

``templates/components/status_modal.html`` is a cross-module component: it
backs the Clients and Products state-change triggers (ADR 0007/0008) and the
price-list triggers that land in later pricing tickets (ADR 0009), so it must
stay operation-agnostic - it owns the dialog, the two submit paths and the
hidden-field plumbing, and nothing else. The operation (which entity, which
word, which URL, which POST fields) belongs entirely to the trigger element.

Like ``test_shell_templates.py``, this module lives in the accounts app tests
because it pins a ``templates/components/`` contract shared across apps rather
than any single app's views; it deliberately exercises no view. The trigger
side of the same contract (each surface's rendered ``data-confirm-*``
attributes) is asserted in the customers/products view tests, and
``TestTheOperationShapes`` declares the trigger contract of the four
operations the module needs - toggle, "Quitar precio", set-default and
sign-out.

Only server-rendered HTML structure and the Alpine/HTMX attribute contract are
checked - no browser, so JS behavior itself is not executed here. What is
pinned is that the component can express every operation the module needs
(mode, tone, repeatable POST fields, explicit swap target) without operation
copy or include parameters, and that it never reintroduces a second
confirmation mechanism (``hx-confirm``/``window.confirm``).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest
from django.template.loader import render_to_string
from django.test import Client, RequestFactory
from django.urls import reverse

from apps.accounts.models import User

#: The shared dialog template is rendered with a request, and the shell's
#: context processors now read the CompanyLogo singleton (ADR 0019), so the
#: render needs the database even though the component itself has no view.
pytestmark = pytest.mark.django_db

# Every ``data-confirm-*`` attribute a trigger may set, as the component reads
# it through the DOM dataset. Pinning the list keeps a trigger from inventing
# an attribute the component silently ignores.
_TRIGGER_ATTRIBUTES = (
    "confirmTitle",
    "confirmEntity",
    "confirmSummary",
    "confirmBody",
    "confirmNote",
    "confirmLabel",
    "confirmCancel",
    "confirmUrl",
    "confirmMethod",
    "confirmMode",
    "confirmTarget",
    "confirmTone",
    "confirmInitialFocus",
)


def _render_modal() -> str:
    request = RequestFactory().get("/")
    return render_to_string("components/status_modal.html", request=request)


def _authenticated_client(user: User) -> Client:
    """A test client already signed in as ``user``.

    Built explicitly rather than via a ``client`` fixture, which would
    shadow pytest-django's own test client (AGENTS.md, Testing).
    """
    django_client = Client()
    assert django_client.login(email=user.email, password="password123")
    return django_client


def _element_with_attribute(html: str, attribute: str) -> str:
    """Return the markup of the element declaring ``attribute``.

    Attribute placement is the contract under test: a dialog-wide behavior
    like ``x-trap`` is only pinned if the test can tell *which* element
    carries it, so the assertions look at the tag's own attribute list
    instead of searching the whole document.
    """
    match = re.search(rf"<[a-z][^>]*\b{re.escape(attribute)}[^>]*>", html)
    assert match is not None, f"no element declares {attribute}"
    return match.group(0)


def _element_with_class(html: str, class_name: str) -> str:
    """Return the markup of the element whose class list holds ``class_name``."""
    match = re.search(rf"<[a-z][^>]*\b{re.escape(class_name)}\b[^>]*>", html)
    assert match is not None, f"no element declares the {class_name} class"
    return match.group(0)


def _attribute_declarations(html: str, name: str) -> list[str]:
    """Return the ``name`` attribute declarations in ``html``.

    Matches an attribute - the name, its Alpine modifiers and a value - so
    prose about the attribute (a template comment, a line in the Alpine
    script) is not counted as a declaration.
    """
    return re.findall(rf"\b{re.escape(name)}[\w.-]*\s*=", html)


class TestSingleDialog:
    """One stable dialog, included exactly once by the Application Shell.

    The dialog used to be included by each surface that had a trigger. It
    is now included by ``templates/base.html`` instead, outside
    ``#main-content``: the shell boosts navigation with
    ``hx-select="#main-content"``, so a dialog inside that element was
    filtered out of every boosted response and could be replaced by a
    navigation at the exact moment a trigger opened it. One include in the
    shell is also what lets a trigger work without its page knowing the
    dialog exists.
    """

    def test_uses_the_stable_component_id(self) -> None:
        html = _render_modal()

        assert 'id="status-modal"' in html
        assert "status_modal_id" not in html

    def test_declares_dialog_semantics(self) -> None:
        html = _render_modal()

        assert 'role="dialog"' in html
        assert 'aria-modal="true"' in html
        assert 'aria-labelledby="status-modal-title"' in html

    @pytest.mark.django_db
    def test_shell_renders_the_dialog_exactly_once(self, usuario_general: User) -> None:
        django_client = _authenticated_client(usuario_general)
        html = django_client.get(reverse("accounts:dashboard")).content.decode()

        assert html.count('id="status-modal"') == 1

    @pytest.mark.django_db
    def test_shell_renders_the_dialog_outside_main_content(
        self, usuario_general: User
    ) -> None:
        """A dialog inside ``#main-content`` dies on the first navigation."""
        django_client = _authenticated_client(usuario_general)
        html = django_client.get(reverse("accounts:dashboard")).content.decode()

        main_open = html.index('id="main-content"')
        main_close = html.index("</main>", main_open)
        modal_index = html.index('id="status-modal"')

        assert main_close < modal_index

    def test_no_surface_includes_the_dialog_itself(self) -> None:
        """Only the shell may include it, or pages drift out of sync."""
        included_by = [
            path.as_posix()
            for path in Path("templates").rglob("*.html")
            if re.search(
                r'\{%\s*include\s*"components/status_modal\.html"',
                path.read_text("utf-8"),
            )
        ]

        assert included_by == ["templates/base.html"]


class TestOperationAgnostic:
    """The component names no operation: no copy, no include parameters."""

    def test_has_no_operation_specific_copy(self) -> None:
        html = _render_modal().lower()

        for word in ("activar", "desactivar", "activación", "status-toggle"):
            assert word not in html

    def test_has_no_legacy_scoped_placeholders(self) -> None:
        html = _render_modal()

        for placeholder in (
            "entity-status-area",
            "entity-row",
            "status_list_prefix",
            "status_detail_target",
        ):
            assert placeholder not in html

    def test_takes_no_include_parameters(self) -> None:
        html = _render_modal()

        for parameter in (
            "status_modal_id",
            "status_activate_title",
            "status_deactivate_title",
            "status_activate_suffix",
            "status_deactivate_suffix",
            "status_activate_button",
            "status_deactivate_button",
        ):
            assert parameter not in html

    def test_reads_the_documented_trigger_attributes(self) -> None:
        html = _render_modal()

        for attribute in _TRIGGER_ATTRIBUTES:
            assert f"dataset.{attribute}" in html

    def test_binds_every_copy_field_from_the_trigger(self) -> None:
        html = _render_modal()

        for binding in (
            'x-text="title"',
            'x-text="entity"',
            'x-text="summary"',
            'x-text="body"',
            'x-text="note"',
            'x-text="label"',
        ):
            assert binding in html
        assert "Cancelar" in html

    def test_inserts_the_trigger_copy_as_text_never_as_markup(self) -> None:
        """Entity names are user input: they must never reach the DOM as HTML."""
        html = _render_modal()

        assert "x-html" not in html
        assert "x-text=" in html


class TestSubmitPaths:
    """HTMX fragment swap and native POST/redirect, one dialog, two forms."""

    def test_renders_exactly_two_forms(self) -> None:
        assert _render_modal().count("<form") == 2

    def test_csrf_token_is_present_in_both_forms(self) -> None:
        assert _render_modal().count("csrfmiddlewaretoken") == 2

    def test_htmx_path_posts_to_the_trigger_url_and_swaps_the_target(self) -> None:
        html = _render_modal()

        assert ':hx-post="url"' in html
        assert ':hx-target="target"' in html
        assert 'hx-swap="outerHTML"' in html
        assert 'hx-select="unset"' in html

    def test_native_path_is_a_post_redirect_form(self) -> None:
        html = _render_modal()

        assert ':action="url"' in html
        assert ':method="method"' in html

    def test_native_path_opts_out_of_htmx_boost(self) -> None:
        """Only the native form needs the escape hatch: the shell boosts
        plain form submissions, while the htmx form carries its own hx-post
        and is therefore never boosted."""
        assert _render_modal().count('hx-boost="false"') == 1


class TestTerminalConfirmation:
    """An optional summary, a supporting note, and the terminal marker."""

    def test_reads_the_optional_summary_and_note(self) -> None:
        html = _render_modal()

        assert "dataset.confirmSummary" in html
        assert "dataset.confirmNote" in html
        assert 'x-text="summary"' in html
        assert 'x-text="note"' in html

    def test_terminal_is_presence_only_and_marks_the_native_form(self) -> None:
        """The marker travels on the form, never on the htmx path.

        A screen-specific enhancement reads it to replace the history entry
        after a full-page confirmation. It is bound on the native form only,
        because the htmx path swaps a fragment and has no destination
        document to replace.
        """
        html = _render_modal()

        assert "trigger.hasAttribute('data-confirm-terminal')" in html
        native_form = re.search(r'<form\b[^>]*:action="url"[^>]*>', html, re.DOTALL)
        assert native_form is not None
        assert ':data-confirm-terminal="terminal' in native_form.group(0)
        assert html.count(":data-confirm-terminal=") == 1


class TestPostFieldsFromTrigger:
    """Repeatable ``data-confirm-field-<name>`` attributes become POST fields."""

    def test_reads_repeatable_field_attributes(self) -> None:
        html = _render_modal()

        assert "data-confirm-field-" in html
        assert "startsWith(" in html

    def test_renders_one_hidden_input_per_field(self) -> None:
        html = _render_modal()

        assert '<template x-for="field in fields"' in html
        assert html.count(':name="field.name"') == 2
        assert html.count(':value="field.value"') == 2

    def test_defaults_the_method_to_post(self) -> None:
        assert "|| 'POST'" in _render_modal()


class TestClosing:
    """The dialog closes on a successful request, or without requesting at all."""

    def test_closes_only_after_a_successful_request(self) -> None:
        html = _render_modal()

        assert "$event.detail.successful" in html
        assert "$event.detail.xhr.status === 200" in html

    def test_escape_closes_the_dialog(self) -> None:
        assert "@keydown.escape.window" in _render_modal()

    def test_cancel_never_submits(self) -> None:
        html = _render_modal()

        # Only the confirm buttons submit; both cancel controls and the
        # backdrop close the dialog without sending anything.
        assert html.count('type="button"') == 2
        assert '@click="close()"' in html


class TestTone:
    """A trigger chooses the confirm-button tone; the default is not destructive."""

    def test_reads_the_tone_attribute(self) -> None:
        assert "dataset.confirmTone" in _render_modal()

    def test_default_tone_is_not_destructive(self) -> None:
        assert "|| 'primary'" in _render_modal()


class TestCancelAction:
    """The safe action can navigate and carry primary emphasis when requested."""

    def test_cancel_url_is_read_from_the_trigger(self) -> None:
        assert "dataset.confirmCancelUrl" in _render_modal()

    def test_cancel_tone_is_allowlisted(self) -> None:
        html = _render_modal()

        assert "dataset.confirmCancelTone === 'primary'" in html
        assert ": 'neutral'" in html

    def test_cancel_primary_uses_the_blue_action_style(self) -> None:
        assert "cancelTone === 'primary' ? 'bg-blue-600 text-white" in _render_modal()

    def test_cancel_navigates_only_when_a_url_is_set(self) -> None:
        html = _render_modal()

        assert html.count("leave(cancelUrl)") == 2
        assert "window.location.href = url" in html
        assert html.count("else { close(); }") == 2

    def test_cancel_navigation_hides_the_dialog_before_leaving(self) -> None:
        html = _render_modal()

        assert "data-confirm-modal" in html
        assert (
            "window.dispatchEvent(new CustomEvent('shell:before-navigation'))" in html
        )
        assert "modal.style.display = 'none'" in html

    def test_anchor_triggers_prevent_their_default_navigation(self) -> None:
        html = _render_modal()

        assert "handleDocumentClick($event)" in html
        assert "event.preventDefault()" in html


class TestNoSecondConfirmationMechanism:
    """One dialog, one confirmation. No hx-confirm, no window.confirm."""

    def test_neither_htmx_confirm_nor_window_confirm_is_used(self) -> None:
        html = _render_modal()

        assert "hx-confirm" not in html
        assert "window.confirm" not in html


class TestDialogAccessibility:
    """A modal dialog must trap focus, hold it while open, and give it back.

    Implemented with Alpine's Focus plugin (``x-trap``), which is why the
    shell must load ``@alpinejs/focus`` *before* the Alpine core - see
    ``TestAlpinePluginOrder`` in ``test_shell_templates.py``.
    """

    def test_traps_focus_while_open(self) -> None:
        assert 'x-trap.inert.noscroll.noautofocus="open"' in _render_modal()

    def test_opacity_and_scroll_of_the_page_are_held_while_open(self) -> None:
        """``.inert`` hides the page from assistive tech; ``.noscroll`` holds it."""
        html = _render_modal()

        assert ".inert" in html
        assert ".noscroll" in html

    def test_does_not_autofocus_so_the_trigger_chooses_the_target(self) -> None:
        """The plugin's own initial focus would ignore the trigger's choice.

        ``x-trap`` resolves initial focus from the first ``[autofocus]`` in
        DOM order, and both submit paths are in the DOM at once - so with
        ``mode="form"`` the *hidden* htmx Cancel button would win. The
        component therefore opts out with ``.noautofocus`` and focuses
        explicitly, aware of the mode.
        """
        assert 'x-trap.inert.noscroll.noautofocus="open"' in _render_modal()

    def test_focus_returns_to_the_trigger(self) -> None:
        """The plugin records the focused element on activation and restores it.

        Nothing to add in the template: returning focus to the trigger is the
        Focus plugin's own behavior, not the component's. What this pins is
        *where* the trap is. The dialog is two nested elements - the overlay
        root (``id="status-modal"``, which owns the Alpine state) and the
        panel inside it (``role="dialog"``) - and the trap must be on the
        panel: the plugin records the focused element when the trap activates,
        so a trap on the overlay root would activate before the panel existed.
        """
        html = _render_modal()

        panel = _element_with_attribute(html, 'role="dialog"')
        assert 'x-trap.inert.noscroll.noautofocus="open"' in panel

    def test_only_one_element_traps_focus(self) -> None:
        """A second trap would restore focus to the wrong element.

        The backdrop is a sibling of the panel, not its parent, so a trap
        there would be a second active trap rather than a stronger one.
        Counted as attribute declarations (``x-trap`` followed by its
        modifiers and a value) so the component's own prose about the
        mechanism - in a template comment and in the Alpine script - is not
        mistaken for a second trap.
        """
        html = _render_modal()

        assert len(_attribute_declarations(html, "x-trap")) == 1
        assert "x-trap" not in _element_with_class(html, "backdrop-blur-sm")
        assert "x-trap" not in _element_with_attribute(html, 'id="status-modal"')

    def test_cancel_and_confirm_both_reachable_from_each_mode(self) -> None:
        """The explicit focus must be able to reach either button per mode."""
        html = _render_modal()

        for ref in ("cancel", "confirm", "cancelForm", "confirmForm"):
            assert f'x-ref="{ref}"' in html

    def test_backdrop_click_still_closes_the_dialog(self) -> None:
        """The trap's ``allowOutsideClick`` default keeps this working."""
        html = _render_modal()

        assert 'class="fixed inset-0 bg-black/50 backdrop-blur-sm"' in html
        assert '@click="close()"' in html

    def test_escape_still_closes_the_dialog(self) -> None:
        assert "@keydown.escape.window" in _render_modal()


class TestInitialFocusIsPerTrigger:
    """Which button gets focus is the trigger's decision, defaulting to confirm."""

    def test_reads_the_attribute(self) -> None:
        assert "dataset.confirmInitialFocus" in _render_modal()

    def test_defaults_to_the_confirm_button(self) -> None:
        assert "|| 'confirm'" in _render_modal()

    def test_cancel_is_selectable(self) -> None:
        html = _render_modal()

        assert "this.initialFocus === 'cancel'" in html
        assert "$refs.cancel" in html
        assert "$refs.cancelForm" in html

    def test_focus_target_follows_the_active_mode(self) -> None:
        """A shape cannot focus a button that ``x-show`` has hidden."""
        html = _render_modal()

        assert "this.mode === 'form' ? this.$refs.confirmForm" in html
        assert "this.mode === 'form' ? this.$refs.cancelForm" in html


class TestDoubleSubmitGuardIsOptIn:
    """The guard is per trigger, never a global flag on the shared dialog.

    Sign-out and the sale confirmation opt in; the state-change triggers
    keep exactly the behavior they had, so a shared component change
    cannot silently alter modules that are already covered by their own
    tests.
    """

    def test_guard_is_read_from_the_trigger_presence(self) -> None:
        assert "trigger.hasAttribute('data-confirm-guard-submit')" in _render_modal()

    def test_confirm_button_is_disabled_only_while_guarding(self) -> None:
        html = _render_modal()

        assert ':disabled="guardSubmit && submitting"' in html
        assert html.count(':disabled="guardSubmit && submitting"') == 2

    def test_submitting_resets_on_every_open(self) -> None:
        """A guarded dialog reopened after a submit must not stay disabled."""
        assert "this.submitting = false" in _render_modal()

    def test_only_the_explicit_destructive_flows_opt_into_the_guard(
        self,
    ) -> None:
        """The state-change triggers stay untouched; the deliberate flows opt in.

        Sign-out must be sent once because it ends the session, the Vendor
        Home's "Descartar venta en curso" must be sent once because it destroys
        the assembled draft, its Nueva venta guard must be sent once because it
        replaces that draft, and the sale confirmation must be sent once
        because it is the transaction itself (UIX-071). None of these is a
        reason for the Clients/Products/Pricing toggles to change behaviour.
        """
        component = "templates/components/status_modal.html"
        offenders = [
            path.as_posix()
            for path in Path("templates").rglob("*.html")
            if path.as_posix() != component
            and "data-confirm-guard-submit" in path.read_text("utf-8")
        ]

        assert sorted(offenders) == [
            "templates/accounts/workspace.html",
            "templates/components/sidebar.html",
            "templates/sales/partials/cart_bar.html",
        ]


# One trigger's complete ``data-confirm-*`` contract. Values are the
# attribute's string value, or ``None`` for a presence-only attribute
# (rendered bare), except ``fields``, which maps a POST field name to its
# value. The shapes are heterogeneous on purpose - that heterogeneity is the
# contract - so they are annotated rather than inferred.
Shape = dict[str, object]

# The three operation shapes the system needs (ADR 0009). Each is the trigger
# contract for one real operation: a state toggle (HTMX fragment swap), a
# "Quitar precio" removal (HTMX fragment swap) and "Marcar como predeterminada"
# (native POST ending in PRG). Only the toggle shape has a landed screen today,
# so the other two are declared here as data instead of being shipped as
# half-built pricing UI: this pins that the component can already express them
# - and that whichever ticket adds the screen writes a trigger with these
# attributes - without waiting for a screen to exist.
_TOGGLE_SHAPE: Shape = {
    "title": "Desactivar producto",
    "entity": "Papa Packaging 45 g",
    "body": "Dejará de ofrecerse en nuevas ventas.",
    "label": "Desactivar",
    "cancel": "Cancelar",
    "url": reverse("products:toggle_status", args=[uuid4()]),
    "method": "POST",
    "mode": "htmx",
    "target": "#product-grid",
    "tone": "danger",
    "fields": {"action": "deactivate", "scope": "list"},
}

_QUIT_PRICE_SHAPE: Shape = {
    "title": "Quitar precio",
    "entity": "Papa Packaging 45 g",
    "body": "El producto quedará sin precio en esta lista.",
    "label": "Quitar precio",
    "cancel": "Cancelar",
    "url": reverse("pricing:manage_items", args=[uuid4()]) + "quitar/",
    "method": "POST",
    "mode": "htmx",
    "target": "#price-grid",
    "tone": "danger",
    "fields": {"action": "remove_price", "product_id": str(uuid4())},
}

_SET_DEFAULT_SHAPE: Shape = {
    "title": "Marcar como predeterminada",
    "entity": "Lista Mayorista",
    "body": "Pasará a ser la lista de precios de respaldo.",
    "label": "Marcar como predeterminada",
    "cancel": "Cancelar",
    "url": reverse("pricing:set_default", args=[uuid4()]),
    "mode": "form",
    "tone": "primary",
    "fields": {},
}

#: Signing out. The one trigger that opts into the double-submit guard, and
#: the only one that puts focus on Cancelar: logging out is incidental, so
#: the safe action should be the one under the caret. No ``entity`` - there
#: is nothing being named - and no ``tone``, so the confirm button is not
#: styled as destructive.
_LOGOUT_SHAPE: Shape = {
    "title": "Cerrar sesión",
    "body": "Se cerrará tu sesión en este dispositivo.",
    "label": "Cerrar sesión",
    "cancel": "Cancelar",
    "url": reverse("accounts:logout"),
    "method": "POST",
    "mode": "form",
    "initial_focus": "cancel",
    "guard_submit": None,
    "fields": {},
}

_OPERATION_SHAPES: dict[str, Shape] = {
    "toggle": _TOGGLE_SHAPE,
    "quit-price": _QUIT_PRICE_SHAPE,
    "set-default": _SET_DEFAULT_SHAPE,
    "logout": _LOGOUT_SHAPE,
}

_DATA_CONFIRM_ATTRIBUTE_RE = re.compile(r'data-confirm-([a-z_-]+)="([^"]*)"')
_DATA_CONFIRM_BARE_ATTRIBUTE_RE = re.compile(r"data-confirm-([a-z_-]+)(?=[ >])")

#: Attributes the component reads by presence rather than through the DOM
#: dataset, so they carry no value and never appear in ``dataset.*``.
_BARE_ATTRIBUTES = ("guard-submit",)

#: The marker that identifies a trigger at all. Not configuration, so a
#: trigger never declares it in its shape and it must not be reported.
_MARKER_ATTRIBUTE = "open"


def _dataset_key(attribute: str) -> str:
    """``cancel`` -> ``confirmCancel``: how the DOM dataset exposes the attribute."""
    head, *rest = attribute.split("-")
    return "confirm" + head.capitalize() + "".join(part.capitalize() for part in rest)


def _trigger_markup(shape: Shape) -> str:
    """Build the trigger element for a shape, exactly as a screen would write it.

    A ``None`` value means a presence-only attribute, rendered bare - the
    component detects it with ``hasAttribute`` rather than reading a value.
    """
    attributes = " ".join(
        (
            f"data-confirm-{str(name).replace('_', '-')}"
            if value is None
            else f'data-confirm-{str(name).replace("_", "-")}="{value}"'
        )
        for name, value in shape.items()
        if name != "fields"
    )
    fields = "".join(
        f' data-confirm-field-{name}="{value}"'
        for name, value in shape["fields"].items()
    )
    return f"<button data-confirm-open {attributes}{fields}>Confirmar</button>"


def _attributes_of(shape: Shape) -> set[str]:
    """The ``data-confirm-*`` names a rendered trigger actually carries."""
    markup = _trigger_markup(shape)
    valued = {attribute for attribute, _ in _DATA_CONFIRM_ATTRIBUTE_RE.findall(markup)}
    bare = {
        attribute
        for attribute in _DATA_CONFIRM_BARE_ATTRIBUTE_RE.findall(markup)
        if attribute not in valued and attribute != _MARKER_ATTRIBUTE
    }
    return valued | bare


def _expected_attributes_of(shape: Shape) -> set[str]:
    """The attribute names a shape declares, in the markup's hyphenated form."""
    expected = {str(key).replace("_", "-") for key in shape if key != "fields"}
    fields = cast("dict[str, str]", shape["fields"])
    return expected | {f"field-{field}" for field in fields}


class TestTheOperationShapes:
    """Toggle, "Quitar precio", set-default and sign-out through one component."""

    def test_each_shape_declares_only_documented_attributes(self) -> None:
        for name, shape in _OPERATION_SHAPES.items():
            assert _attributes_of(shape) == _expected_attributes_of(shape), name

    def test_component_reads_every_attribute_each_shape_sets(self) -> None:
        """A rename on either side of the contract breaks here."""
        html = _render_modal()

        for name, shape in _OPERATION_SHAPES.items():
            for attribute in _attributes_of(shape):
                if attribute.startswith("field-"):
                    continue
                if attribute in _BARE_ATTRIBUTES:
                    # Presence-only: read with hasAttribute, never dataset.*.
                    assert f"hasAttribute('data-confirm-{attribute}')" in html, (
                        f"{name}/{attribute}"
                    )
                    continue
                assert f"dataset.{_dataset_key(attribute)}" in html, (
                    f"{name}/{attribute}"
                )

    def test_each_shape_binds_its_copy_to_the_dialog(self) -> None:
        html = _render_modal()

        for name in _OPERATION_SHAPES:
            for copy_field in ("title", "entity", "body", "label"):
                assert f'x-text="{copy_field}"' in html, f"{name}/{copy_field}"
        # A shape that omits "method" still posts, via the component default.
        assert "|| 'POST'" in html

    def test_fragment_operations_swap_an_explicit_target(self) -> None:
        html = _render_modal()

        for name in ("toggle", "quit-price"):
            shape = _OPERATION_SHAPES[name]
            assert shape["target"] in _trigger_markup(shape)
            assert shape["mode"] == "htmx", name
        assert ':hx-target="target"' in html

    def test_set_default_uses_the_native_post_redirect_path(self) -> None:
        """Its effect is list-wide, so it must survive a full page reload."""
        html = _render_modal()
        shape = _SET_DEFAULT_SHAPE

        assert shape["mode"] == "form"
        assert "target" not in shape, "set-default must not ask for an htmx swap target"
        assert ':action="url"' in html
        assert ':method="method"' in html
        # The shell boosts plain form submissions, so this one form opts out.
        assert 'hx-boost="false"' in html

    def test_logout_uses_the_native_post_redirect_path(self) -> None:
        """Sign-out ends in a redirect, and logout has always been POST-only.

        The confirmation changes what the user clicks, never the request:
        ``LogoutView`` still refuses GET, so a link or an HTMX-boosted form
        cannot log anyone out without going through the dialog.
        """
        shape = _LOGOUT_SHAPE
        html = _render_modal()

        assert shape["mode"] == "form"
        assert shape["method"] == "POST"
        assert ':action="url"' in html
        assert ':method="method"' in html

    def test_logout_puts_focus_on_cancel(self) -> None:
        """Signing out is incidental; the safe action gets the caret."""
        assert _LOGOUT_SHAPE["initial_focus"] == "cancel"
        assert "dataset.confirmInitialFocus" in _render_modal()

    def test_logout_is_the_only_guarded_operation(self) -> None:
        """The guard is opt-in, and only the sign-out trigger opts in."""
        guarded = {
            name for name, shape in _OPERATION_SHAPES.items() if "guard_submit" in shape
        }

        assert guarded == {"logout"}

    def test_guard_arms_on_submit_not_on_a_button_click(self) -> None:
        """A second Enter must not send a second POST.

        Binding the guard to the button's ``click`` misses the keyboard path
        entirely: pressing Enter in a text field submits the form without
        ever clicking the button, so the confirm button would never be
        disabled. The form's own ``submit`` event covers both.
        """
        html = _render_modal()

        assert '@submit="if (guardSubmit) { submitting = true; }"' in html
        assert ':disabled="guardSubmit && submitting"' in html
        # Both submit paths are covered, not just the sign-out one.
        assert html.count('@submit="if (guardSubmit) { submitting = true; }"') == 2
        assert '@click="if (guardSubmit)' not in html

    def test_icon_is_trigger_selected_and_allowlisted(self) -> None:
        html = _render_modal()

        assert "dataset.confirmIcon" in html
        assert "['danger', 'info'].includes(requestedIcon)" in html
        assert "x-if=\"icon === 'danger'\"" in html
        assert "x-if=\"icon === 'info'\"" in html

    def test_no_trigger_asks_for_an_icon(self) -> None:
        """The 11 state-change triggers must look exactly as they did."""
        assert all("icon" not in shape for shape in _OPERATION_SHAPES.values())
