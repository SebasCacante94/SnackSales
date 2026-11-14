"""UIX-089: every module's way back speaks the one interactive blue standard.

The legal reference is the ``← Volver a Existencias`` link of Conteo, which
already matched what UIX-072 established for the sales actions. The screens
below are the module form/detail surfaces the ticket named; each is rendered
through the Application Shell so the assertion runs against the same markup a
User receives, not against a template source.
"""

from __future__ import annotations

import re
from typing import cast

import pytest
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import AdministratorFactory, VendorFactory
from tests.sessions import screen_markup, signed_in_as

pytestmark = pytest.mark.django_db

ARROW = "←"
STANDARD_CLASSES = (
    "inline-flex",
    "items-center",
    "gap-1",
    "text-sm",
    "font-medium",
    "text-blue-600",
    "hover:text-blue-800",
    "hover:underline",
)


def _back_link(markup: str, label: str) -> str:
    """Return the whole anchor whose visible text is the arrow plus ``label``."""
    pattern = rf"<a\b[^>]*>\s*{re.escape(ARROW)}\s*{re.escape(label)}"
    match = re.search(pattern, markup, re.DOTALL)
    assert match is not None, f"no back link labelled {label!r}"
    end = markup.index("</a>", match.start()) + len("</a>")
    return markup[match.start() : end]


def _assert_standard(anchor: str) -> None:
    """Assert the anchor carries every class of the Conteo reference."""
    missing = [name for name in STANDARD_CLASSES if name not in anchor]
    assert not missing, f"back link is missing {missing}: {anchor}"
    assert "text-gray-600" not in anchor, (
        f"back link still uses the retired gray secondary text: {anchor}"
    )


@pytest.mark.parametrize(
    ("url_name", "label"),
    [
        ("products:create", "Volver a Gestión de productos"),
        ("pricing:create", "Volver a Gestión de listas de precios"),
        ("customers:create", "Volver a Gestión de clientes"),
        ("accounts:users_create", "Volver a la gestión de usuarios"),
        ("inventory:movements", "Volver a Existencias"),
    ],
)
def test_module_screens_should_use_the_shared_back_link(
    url_name: str, label: str
) -> None:
    """Each module surface ships the same arrow, palette, and hover state."""
    admin = cast(User, AdministratorFactory())

    markup = screen_markup(signed_in_as(admin).get(reverse(url_name)))

    _assert_standard(_back_link(markup, label))


def test_user_detail_should_use_the_shared_back_link() -> None:
    """Detail screens share the form screens' way back."""
    admin = cast(User, AdministratorFactory())
    target = cast(User, VendorFactory())

    markup = screen_markup(
        signed_in_as(admin).get(reverse("accounts:users_detail", args=[target.pk]))
    )

    _assert_standard(_back_link(markup, "Volver a la gestión de usuarios"))
