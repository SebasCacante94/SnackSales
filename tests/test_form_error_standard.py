"""UIX-088: the transversal error state of form controls.

The standard has two halves that are asserted here at the HTTP seam:

* every rejected field leaves the server with ``aria-invalid="true"`` plus an
  error block that names the control it belongs to, so the red state and its
  message can be found without guessing from layout;
* the Application Shell loads one controller that paints the standard classes,
  clears them on the first ``input``/``change`` and rescans every HTMX swap.

The screens below are the four create forms plus the self-service profile and
the custom territory combobox. There is no browser in this suite: what is
pinned is the markup contract and the script's explicit behavior, the same
seam the login flash-message tests use.
"""

from __future__ import annotations

import re
from typing import cast

import pytest
from django.test import Client as DjangoTestClient
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import AdministratorFactory, VendorFactory
from tests.markup import page_head
from tests.sessions import screen_markup, signed_in_as

pytestmark = pytest.mark.django_db

PROFILE_URL = reverse("accounts:my_profile")
USER_CREATE_URL = reverse("accounts:users_create")
PRODUCT_CREATE_URL = reverse("products:create")
PRICE_LIST_CREATE_URL = reverse("pricing:create")
CLIENT_CREATE_URL = reverse("customers:create")


def _input_tag(markup: str, name: str) -> str:
    """Return the opening ``<input>`` tag carrying ``name``.

    The page has many controls; slicing the exact tag keeps an assertion about
    ``aria-invalid`` bound to the field the test names instead of any input
    that happens to appear earlier in the document.
    """
    match = re.search(
        rf'<input\b[^>]*\bname="{re.escape(name)}"[^>]*>',
        markup,
        re.DOTALL,
    )
    assert match is not None, f"no input named {name!r} in the markup"
    return match.group(0)


def _field_error_messages(markup: str) -> list[str]:
    """Return the text of every rendered field-error node.

    The password card ships a client-validation script that also contains the
    generic required sentence, so a whole-markup substring search can no longer
    tell a rendered message from a script constant. Scoping to the nodes keeps
    the assertion about what the identity form actually rendered.
    """
    return [
        text.strip()
        for text in re.findall(
            r"<p\b[^>]*\bdata-field-error\b[^>]*>(.*?)</p>",
            markup,
            re.DOTALL,
        )
    ]


def _assert_server_error_state(
    markup: str, *, field_name: str, field_id: str, message: str
) -> None:
    """Assert the shared server-side contract for one rejected field."""
    tag = _input_tag(markup, field_name)
    assert 'aria-invalid="true"' in tag
    assert f'aria-describedby="{field_id}_error"' in tag
    assert f'id="{field_id}_error"' in markup
    assert f'data-field-for="{field_id}"' in markup
    assert message in markup


class TestGlobalController:
    """The shell ships the one controller and the one visual contract."""

    def test_shell_should_load_the_controller_once(self) -> None:
        markup = (
            signed_in_as(cast(User, VendorFactory())).get(PROFILE_URL).content.decode()
        )

        assert markup.count("function handleEdit(event)") == 1
        assert "document.addEventListener('input', handleEdit, true);" in markup
        assert "document.addEventListener('change', handleEdit, true);" in markup
        assert "document.addEventListener('htmx:afterSwap'" in markup

    def test_controller_should_paint_and_clear_the_standard_classes(self) -> None:
        markup = (
            signed_in_as(cast(User, VendorFactory())).get(PROFILE_URL).content.decode()
        )

        for css_class in (
            "border-red-500",
            "bg-red-50/30",
            "focus:outline-none",
            "focus:ring-2",
            "focus:ring-red-500/25",
            "focus:border-red-500",
        ):
            assert f"'{css_class}'" in markup
        assert "control.setAttribute('aria-invalid', 'false');" in markup
        assert "node.hidden = true;" in markup
        assert "node.style.display = 'none';" in markup
        # The optional focus utilities are tracked, so clearing a server error
        # never strips a base class the form already owned (inventory, sales).
        assert "var addedClasses = new WeakMap();" in markup
        assert "addedClasses.delete(control);" in markup
        assert (
            "scope.querySelectorAll('[aria-invalid=\"true\"]').forEach(markInvalid);"
            in markup
        )
        assert "scope.querySelectorAll('[data-field-error]').forEach" in markup

    def test_head_should_paint_the_invalid_attribute_before_javascript(self) -> None:
        head = page_head(
            signed_in_as(cast(User, VendorFactory())).get(PROFILE_URL).content.decode()
        )

        assert '[aria-invalid="true"]' in head
        assert "border-color: #ef4444 !important;" in head
        assert "background-color: rgb(254 242 242 / 0.3) !important;" in head
        assert "box-shadow: 0 0 0 2px rgb(239 68 68 / 0.25) !important;" in head

    def test_standalone_login_should_ship_the_same_contract(self) -> None:
        """Login is outside the shell, so it includes the controller directly."""
        markup = DjangoTestClient().get(reverse("accounts:login")).content.decode()

        assert "function handleEdit(event)" in markup
        assert '[aria-invalid="true"]' in markup
        assert "border-color: #ef4444 !important;" in markup


class TestProfileSpecificCopy:
    """The profile names the field instead of using the generic sentence."""

    def test_blank_first_name_should_render_its_own_sentence_and_state(self) -> None:
        user = cast(User, VendorFactory(first_name="Ana", last_name="Gómez"))

        markup = screen_markup(
            signed_in_as(user).post(
                PROFILE_URL,
                {"form": "identity", "first_name": "", "last_name": "Gómez"},
            )
        )

        _assert_server_error_state(
            markup,
            field_name="first_name",
            field_id="id_first_name",
            message="El nombre es obligatorio.",
        )
        assert "Este campo es obligatorio." not in _field_error_messages(markup)

    def test_blank_last_name_should_render_its_own_sentence_and_state(self) -> None:
        user = cast(User, VendorFactory(first_name="Ana", last_name="Gómez"))

        markup = screen_markup(
            signed_in_as(user).post(
                PROFILE_URL,
                {"form": "identity", "first_name": "Ana", "last_name": ""},
            )
        )

        _assert_server_error_state(
            markup,
            field_name="last_name",
            field_id="id_last_name",
            message="El apellido es obligatorio.",
        )
        assert "Este campo es obligatorio." not in _field_error_messages(markup)


class TestUserCreateSpecificCopy:
    """UIX-090: the user form names each field instead of the generic sentence."""

    def test_back_link_should_use_the_blue_interactive_standard(self) -> None:
        markup = screen_markup(
            signed_in_as(cast(User, AdministratorFactory())).get(USER_CREATE_URL)
        )

        link = re.search(
            r"<a\b[^>]*>\s*← Volver a la gestión de usuarios",
            markup,
            re.DOTALL,
        )
        assert link is not None
        for css_class in ("text-blue-600", "hover:text-blue-800", "hover:underline"):
            assert css_class in link.group(0)

    def test_blank_fields_should_render_field_specific_required_messages(self) -> None:
        admin = cast(User, AdministratorFactory())

        markup = screen_markup(
            signed_in_as(admin).post(
                USER_CREATE_URL,
                {"first_name": "", "last_name": "", "email": ""},
            )
        )

        _assert_server_error_state(
            markup,
            field_name="first_name",
            field_id="id_first_name",
            message="El nombre es obligatorio.",
        )
        _assert_server_error_state(
            markup,
            field_name="last_name",
            field_id="id_last_name",
            message="El apellido es obligatorio.",
        )
        _assert_server_error_state(
            markup,
            field_name="email",
            field_id="id_email",
            message="El correo electrónico es obligatorio.",
        )
        assert "Este campo es obligatorio." not in markup

    def test_invalid_email_should_render_the_format_sentence(self) -> None:
        admin = cast(User, AdministratorFactory())

        markup = screen_markup(
            signed_in_as(admin).post(
                USER_CREATE_URL,
                {
                    "first_name": "Ana",
                    "last_name": "Gómez",
                    "email": "no-es-un-correo",
                },
            )
        )

        _assert_server_error_state(
            markup,
            field_name="email",
            field_id="id_email",
            message="Ingresa un correo electrónico válido.",
        )

    def test_duplicate_email_should_name_the_registered_conflict(self) -> None:
        other = cast(User, VendorFactory())
        admin = cast(User, AdministratorFactory())

        markup = screen_markup(
            signed_in_as(admin).post(
                USER_CREATE_URL,
                {
                    "first_name": "Ana",
                    "last_name": "Gómez",
                    "email": other.email,
                },
            )
        )

        _assert_server_error_state(
            markup,
            field_name="email",
            field_id="id_email",
            message="Ya existe un usuario registrado con este correo electrónico.",
        )
        assert "Ya existe un usuario con este correo electrónico." not in markup


class TestCreateScreensErrorState:
    """The same rejected-field contract is present on the Administrator forms."""

    def test_product_create_blank_name_should_render_the_standard_state(self) -> None:
        admin = cast(User, AdministratorFactory())

        markup = screen_markup(
            signed_in_as(admin).post(
                PRODUCT_CREATE_URL,
                {"name": "", "code": "", "description": ""},
            )
        )

        _assert_server_error_state(
            markup,
            field_name="name",
            field_id="id_name",
            message="El nombre del producto es obligatorio.",
        )

    def test_price_list_create_blank_name_should_render_the_standard_state(
        self,
    ) -> None:
        admin = cast(User, AdministratorFactory())

        markup = screen_markup(
            signed_in_as(admin).post(
                PRICE_LIST_CREATE_URL,
                {"name": "   ", "code": ""},
            )
        )

        _assert_server_error_state(
            markup,
            field_name="name",
            field_id="id_name",
            message="El nombre de la lista de precios es obligatorio.",
        )

    def test_client_create_blank_business_name_should_render_the_standard_state(
        self,
    ) -> None:
        admin = cast(User, AdministratorFactory())

        markup = screen_markup(
            signed_in_as(admin).post(
                CLIENT_CREATE_URL,
                {
                    "business_name": "",
                    "first_name": "Ana",
                    "first_last_name": "Gómez",
                },
            )
        )

        _assert_server_error_state(
            markup,
            field_name="business_name",
            field_id="id_business_name",
            message="El nombre comercial es obligatorio.",
        )

    def test_client_combobox_error_should_mark_the_custom_input(self) -> None:
        """The hand-written territory input declares its own ``aria-invalid``."""
        admin = cast(User, AdministratorFactory())

        markup = screen_markup(
            signed_in_as(admin).post(
                CLIENT_CREATE_URL,
                {
                    "business_name": "Tienda Nueva",
                    "first_name": "Ana",
                    "first_last_name": "Gómez",
                    "municipality": "MEDELLÍN",
                },
            )
        )

        input_tag = _input_tag(markup, "municipality")
        assert 'aria-invalid="true"' in input_tag
        assert 'aria-describedby="id_municipality_error"' in input_tag
        assert 'id="id_municipality_error"' in markup
        assert 'data-field-for="id_municipality"' in markup
