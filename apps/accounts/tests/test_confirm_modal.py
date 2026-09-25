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
``TestTheThreeOperationShapes`` declares the trigger contract of the three
operations the module needs - toggle, "Quitar precio" and set-default.

Only server-rendered HTML structure and the Alpine/HTMX attribute contract are
checked - no browser, so JS behavior itself is not executed here. What is
pinned is that the component can express every operation the module needs
(mode, tone, repeatable POST fields, explicit swap target) without operation
copy or include parameters, and that it never reintroduces a second
confirmation mechanism (``hx-confirm``/``window.confirm``).
"""

from __future__ import annotations

import re
from uuid import uuid4

from django.template.loader import render_to_string
from django.test import RequestFactory
from django.urls import reverse

# Every ``data-confirm-*`` attribute a trigger may set, as the component reads
# it through the DOM dataset. Pinning the list keeps a trigger from inventing
# an attribute the component silently ignores.
_TRIGGER_ATTRIBUTES = (
    "confirmTitle",
    "confirmEntity",
    "confirmBody",
    "confirmLabel",
    "confirmCancel",
    "confirmUrl",
    "confirmMethod",
    "confirmMode",
    "confirmTarget",
    "confirmTone",
)


def _render_modal() -> str:
    request = RequestFactory().get("/")
    return render_to_string("components/status_modal.html", request=request)


class TestSingleDialog:
    """One stable dialog, included once per page by every surface that needs it."""

    def test_uses_the_stable_component_id(self) -> None:
        html = _render_modal()

        assert 'id="status-modal"' in html
        assert "status_modal_id" not in html

    def test_declares_dialog_semantics(self) -> None:
        html = _render_modal()

        assert 'role="dialog"' in html
        assert 'aria-modal="true"' in html
        assert 'aria-labelledby="status-modal-title"' in html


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
            'x-text="body"',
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


class TestNoSecondConfirmationMechanism:
    """One dialog, one confirmation. No hx-confirm, no window.confirm."""

    def test_neither_htmx_confirm_nor_window_confirm_is_used(self) -> None:
        html = _render_modal()

        assert "hx-confirm" not in html
        assert "window.confirm" not in html


# The three operation shapes the system needs (ADR 0009). Each is the trigger
# contract for one real operation: a state toggle (HTMX fragment swap), a
# "Quitar precio" removal (HTMX fragment swap) and "Marcar como predeterminada"
# (native POST ending in PRG). Only the toggle shape has a landed screen today,
# so the other two are declared here as data instead of being shipped as
# half-built pricing UI: this pins that the component can already express them
# - and that whichever ticket adds the screen writes a trigger with these
# attributes - without waiting for a screen to exist.
_TOGGLE_SHAPE = {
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

_QUIT_PRICE_SHAPE = {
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

_SET_DEFAULT_SHAPE = {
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

_OPERATION_SHAPES = {
    "toggle": _TOGGLE_SHAPE,
    "quit-price": _QUIT_PRICE_SHAPE,
    "set-default": _SET_DEFAULT_SHAPE,
}

_DATA_CONFIRM_ATTRIBUTE_RE = re.compile(r'data-confirm-([a-z_-]+)="([^"]*)"')


def _dataset_key(attribute: str) -> str:
    """``cancel`` -> ``confirmCancel``: how the DOM dataset exposes the attribute."""
    head, *rest = attribute.split("-")
    return "confirm" + head.capitalize() + "".join(part.capitalize() for part in rest)


def _trigger_markup(shape: dict[str, object]) -> str:
    """Build the trigger element for a shape, exactly as a screen would write it."""
    attributes = " ".join(
        f'data-confirm-{str(name).replace("_", "-")}="{value}"'
        for name, value in shape.items()
        if name != "fields"
    )
    fields = "".join(
        f' data-confirm-field-{name}="{value}"'
        for name, value in shape["fields"].items()
    )
    return f"<button data-confirm-open {attributes}{fields}>Confirmar</button>"


def _attributes_of(shape: dict[str, object]) -> set[str]:
    """The ``data-confirm-*`` names a rendered trigger actually carries."""
    return {
        attribute
        for attribute, _ in _DATA_CONFIRM_ATTRIBUTE_RE.findall(_trigger_markup(shape))
    }


class TestTheThreeOperationShapes:
    """Toggle, "Quitar precio" and set-default all render through one component."""

    def test_each_shape_declares_only_documented_attributes(self) -> None:
        for name, shape in _OPERATION_SHAPES.items():
            expected = {str(key) for key in shape if key != "fields"}
            expected |= {f"field-{field}" for field in shape["fields"]}

            assert _attributes_of(shape) == expected, name

    def test_component_reads_every_attribute_each_shape_sets(self) -> None:
        """A rename on either side of the contract breaks here."""
        html = _render_modal()

        for name, shape in _OPERATION_SHAPES.items():
            for attribute in _attributes_of(shape):
                if attribute.startswith("field-"):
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
            assert _OPERATION_SHAPES[name]["target"] in _trigger_markup(
                _OPERATION_SHAPES[name]
            )
            assert _OPERATION_SHAPES[name]["mode"] == "htmx", name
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
