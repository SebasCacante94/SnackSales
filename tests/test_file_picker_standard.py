"""UIX-099: both image pickers render one visual contract.

Empresa's file input owns its visible box; Productos' input sits inside the
card that owns it. Those boxes are deliberately different, but the picker
button, the neutral status text and the blue hover feedback must be the same
on both screens - which is exactly what this suite pins, at the HTTP seam,
without a browser. It also guards Productos from drifting back to the
browser's native gray button.
"""

from __future__ import annotations

import re
from typing import cast

import pytest
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import AdministratorFactory
from apps.products.models import Product
from apps.products.tests.factories import ProductFactory
from tests.markup import input_opening_tag
from tests.sessions import screen_markup, signed_in_as

pytestmark = pytest.mark.django_db

#: The soft-blue picker button and its hover state, as the ticket spells it.
FILE_PICKER_CLASSES = (
    "file:cursor-pointer",
    "file:mr-4",
    "file:py-1.5",
    "file:px-3.5",
    "file:rounded-md",
    "file:border-0",
    "file:text-sm",
    "file:font-semibold",
    "file:bg-blue-50",
    "file:text-blue-700",
    "hover:file:bg-blue-100",
    "group-hover:file:bg-blue-100",
)


def _markup(url_name: str, *args: object) -> str:
    """Render a screen as an Administrator and return its own region."""
    admin = cast(User, AdministratorFactory())
    url = reverse(url_name, args=args)
    return screen_markup(signed_in_as(admin).get(url))


def _file_picker_tokens(tag: str) -> list[str]:
    """Return the ``file:``/``hover:file:`` class tokens of an input tag."""
    class_match = re.search(r'class="([^"]*)"', tag)
    assert class_match is not None, f"input has no class attribute: {tag}"
    return [
        token
        for token in class_match.group(1).split()
        if token.startswith("file:") or token.startswith("hover:file:")
    ]


def _label_classes(markup: str, field_id: str) -> list[set[str]]:
    """Return the class sets of every label pointing at ``field_id``."""
    tags = re.findall(rf'<label\b[^>]*\bfor="{re.escape(field_id)}"[^>]*>', markup)
    classes: list[set[str]] = []
    for tag in tags:
        found = re.search(r'class="([^"]*)"', tag)
        if found is not None:
            classes.append(set(found.group(1).split()))
    return classes


@pytest.mark.parametrize(
    ("url_name", "field_id"),
    [
        ("company:identity", "id_image"),
        ("products:create", "id_photo"),
    ],
)
def test_image_pickers_should_share_the_button_and_status_style(
    url_name: str, field_id: str
) -> None:
    """The button and the text next to it are identical on both screens."""
    tag = input_opening_tag(_markup(url_name), field_id)

    missing = [name for name in FILE_PICKER_CLASSES if name not in tag]
    assert not missing, f"{url_name} is missing {missing}: {tag}"
    assert "text-sm text-gray-600" in tag
    assert "file:bg-gray-100" not in tag
    assert "file:text-gray-700" not in tag
    assert "file:border-r" not in tag


def test_both_create_screens_should_render_the_same_file_button() -> None:
    """Homologation is exact, not merely "both look blue"."""
    company = _file_picker_tokens(
        input_opening_tag(_markup("company:identity"), "id_image")
    )
    products = _file_picker_tokens(
        input_opening_tag(_markup("products:create"), "id_photo")
    )

    assert company
    assert company == products


def test_product_update_should_render_the_same_file_button() -> None:
    """The edit screen shares the create control, including its style."""
    product = cast(Product, ProductFactory())
    product_markup = _markup("products:update", product.pk)

    tokens = _file_picker_tokens(input_opening_tag(product_markup, "id_photo"))
    company_tokens = _file_picker_tokens(
        input_opening_tag(_markup("company:identity"), "id_image")
    )

    assert tokens == company_tokens


def test_each_picker_should_highlight_its_box_on_hover() -> None:
    """Hovering any point of the box lights both its border and its pill."""
    company_body = _markup("company:identity")
    company_tag = input_opening_tag(company_body, "id_image")
    assert "hover:border-blue-400" in company_tag
    assert "transition-colors" in company_tag
    assert "cursor-pointer" in company_tag
    assert "file:cursor-pointer" in company_tag
    assert "group-hover:file:bg-blue-100" in company_tag
    assert re.search(
        r'<div class="group">\s*<input\b[^>]*\bid="id_image"',
        company_body,
        re.DOTALL,
    )

    product_body = _markup("products:create")
    dropzones = _label_classes(product_body, "id_photo")
    assert any(
        {"group", "hover:border-blue-400", "transition-colors", "cursor-pointer"}
        <= classes
        for classes in dropzones
    )
    product_tag = input_opening_tag(product_body, "id_photo")
    assert "file:cursor-pointer" in product_tag
    assert "group-hover:file:bg-blue-100" in product_tag
