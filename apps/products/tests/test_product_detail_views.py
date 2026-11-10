"""Tests for the Administrator product detail (products:detail, ticket 03).

Read-only detail screen for a single Product at ``/productos/<uuid>/``,
gated by ``products.view`` and rendered inside the Application Shell with
``active_nav = "products:admin_list"``. Both active and inactive Products
render 200 (soft deactivation must never hide history, BR-009); an unknown
UUID 404s. The screen shows photo (or the inline SVG placeholder), name,
code ("No definido" when empty), description, status, and creation date -
never prices. The "Editar" and Activar/Desactivar affordances are shown
only with the matching effective permissions (``products.update`` /
``products.deactivate``).
"""

import re
from io import BytesIO
from typing import cast
from uuid import uuid4

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from apps.accounts.models import User
from apps.accounts.tests.factories import AdminFactory, AdministratorFactory
from apps.products.tests.factories import ProductFactory
from apps.products.tests.http_auth import _admin_with, _login
from tests.markup import confirm_trigger_count, page_body

pytestmark = pytest.mark.django_db

_ACTIVE_NAV_RE = re.compile(r'<main id="main-content"[^>]*\sdata-active-nav="([^"]*)"')

# Label of each detail row in product_detail.html, keyed by model field.
FIELD_LABELS = {
    "code": "Código",
    "description": "Descripción",
}


def _make_photo(name: str = "detail.png") -> SimpleUploadedFile:
    """Return a small valid PNG for photo rendering tests."""
    buffer = BytesIO()
    Image.new("RGB", (8, 8), color="red").save(buffer, format="PNG")
    buffer.seek(0)
    return SimpleUploadedFile(name, buffer.read(), content_type="image/png")


def _detail_url(pk: object) -> str:
    return reverse("products:detail", args=[pk])


def _dd_value(content: str, label: str) -> str:
    """Return the rendered value of the detail row labelled ``label``."""
    match = re.search(
        rf'{re.escape(label)}</dt>\s*<dd class="col-span-2 text-sm text-gray-900">'
        r"(.*?)</dd>",
        content,
        re.DOTALL,
    )
    assert match is not None, f"Detail row for label {label!r} not found"
    return match.group(1)


class TestProductDetailPermissions:
    """Permission gating: products.view controls access."""

    def test_view_permission_holder_can_reach_detail(self) -> None:
        admin = _admin_with("products.view")
        product = ProductFactory()

        response = _login(admin).get(_detail_url(product.pk))

        assert response.status_code == 200

    def test_missing_products_view_is_forbidden(self) -> None:
        admin = _admin_with("products.create")
        product = ProductFactory()

        response = _login(admin).get(_detail_url(product.pk))

        assert response.status_code == 403

    def test_user_without_any_catalog_permission_is_forbidden(self) -> None:
        product = ProductFactory()

        response = _login(_admin_with()).get(_detail_url(product.pk))

        assert response.status_code == 403

    def test_anonymous_redirects_to_login(self) -> None:
        product = ProductFactory()

        response = Client().get(_detail_url(product.pk))

        assert response.status_code == 302
        assert "login" in response["Location"]

    def test_superuser_is_denied_the_business_detail(self) -> None:
        """The technical superuser never reaches a business screen (ADR 0014)."""
        product = ProductFactory()

        response = _login(cast(User, AdminFactory())).get(_detail_url(product.pk))

        assert response.status_code == 302
        assert response["Location"] == reverse("admin:index")


class TestProductDetailResolution:
    """Object resolution: active/inactive 200, missing 404."""

    def test_active_product_returns_200(self) -> None:
        admin = _admin_with("products.view")
        product = ProductFactory(is_active=True)

        response = _login(admin).get(_detail_url(product.pk))

        assert response.status_code == 200

    def test_inactive_product_returns_200(self) -> None:
        admin = _admin_with("products.view")
        product = ProductFactory(is_active=False)

        response = _login(admin).get(_detail_url(product.pk))

        assert response.status_code == 200

    def test_nonexistent_uuid_returns_404(self) -> None:
        admin = _admin_with("products.view")

        response = _login(admin).get(_detail_url(uuid4()))

        assert response.status_code == 404


class TestProductDetailShell:
    """Application Shell and active_nav contract."""

    def test_renders_inside_application_shell(self) -> None:
        admin = _admin_with("products.view")
        product = ProductFactory()

        response = _login(admin).get(_detail_url(product.pk))
        content = response.content.decode()

        assert 'class="shell-sidebar' in content
        assert '<main id="main-content"' in content

    def test_active_nav_is_products_admin_list(self) -> None:
        admin = _admin_with("products.view")
        product = ProductFactory()

        response = _login(admin).get(_detail_url(product.pk))
        content = response.content.decode()

        match = _ACTIVE_NAV_RE.search(content)
        assert match is not None
        assert match.group(1) == "products:admin_list"

    def test_page_title_is_detalle_de_producto(self) -> None:
        admin = _admin_with("products.view")
        product = ProductFactory()

        response = _login(admin).get(_detail_url(product.pk))
        content = response.content.decode()

        assert 'data-page-title="Detalle de producto"' in content

    def test_exactly_one_sidebar_item_highlighted(self) -> None:
        admin = AdministratorFactory()
        product = ProductFactory()

        response = _login(admin).get(_detail_url(product.pk))
        content = response.content.decode()

        assert content.count('data-nav-name="products:admin_list"') == 1


class TestProductDetailRendering:
    """Rendered fields and visual state."""

    def test_name_rendered(self) -> None:
        admin = _admin_with("products.view")
        product = ProductFactory(name="Papas Aurora Bolsa Grande")

        response = _login(admin).get(_detail_url(product.pk))
        content = response.content.decode()

        assert "Papas Aurora Bolsa Grande" in content

    def test_code_rendered(self) -> None:
        admin = _admin_with("products.view")
        product = ProductFactory(code="PROD-001")

        response = _login(admin).get(_detail_url(product.pk))
        content = response.content.decode()

        assert _dd_value(content, FIELD_LABELS["code"]) == "PROD-001"

    def test_created_at_rendered(self) -> None:
        admin = _admin_with("products.view")
        product = ProductFactory()

        response = _login(admin).get(_detail_url(product.pk))
        content = response.content.decode()

        localized = timezone.localtime(product.created_at)
        assert localized.strftime("%d/%m/%Y") in content


class TestProductDetailStatus:
    """Visual status indicators for active/inactive products."""

    def test_active_product_shows_activo_badge(self) -> None:
        admin = _admin_with("products.view")
        product = ProductFactory(is_active=True)

        response = _login(admin).get(_detail_url(product.pk))
        content = response.content.decode()

        assert "Activo" in content
        assert "Inactivo" not in content

    def test_inactive_product_shows_inactivo_badge(self) -> None:
        admin = _admin_with("products.view")
        product = ProductFactory(is_active=False)

        response = _login(admin).get(_detail_url(product.pk))
        content = response.content.decode()

        assert "Inactivo" in content


class TestProductDetailOptionalFields:
    """Empty optional fields state it politely, never None or blank."""

    @pytest.mark.parametrize(
        ("field_name", "empty_label"),
        [
            ("code", "No definido"),
            ("description", "No especificado"),
        ],
    )
    def test_empty_optional_field_shows_its_label(
        self, field_name: str, empty_label: str
    ) -> None:
        admin = _admin_with("products.view")
        product = ProductFactory(**{field_name: ""})

        response = _login(admin).get(_detail_url(product.pk))
        content = response.content.decode()

        assert ">None<" not in content
        assert _dd_value(content, FIELD_LABELS[field_name]) == empty_label

    def test_populated_optional_fields_show_the_values(self) -> None:
        admin = _admin_with("products.view")
        product = ProductFactory(code="PROD-002", description="Sabor a limón 150g")

        response = _login(admin).get(_detail_url(product.pk))
        content = response.content.decode()

        assert _dd_value(content, FIELD_LABELS["code"]) == "PROD-002"
        assert _dd_value(content, FIELD_LABELS["description"]) == "Sabor a limón 150g"


class TestProductDetailPhoto:
    """Photo renders an <img>; absence renders the inline SVG placeholder."""

    def test_photo_present_renders_img(self) -> None:
        admin = _admin_with("products.view")
        product = ProductFactory(photo=_make_photo(), name="Papas Con Foto")

        response = _login(admin).get(_detail_url(product.pk))
        content = response.content.decode()

        assert "<img" in content
        assert product.photo.url in content
        assert 'class="h-16 w-16 text-gray-300"' not in content

    def test_photo_absent_renders_placeholder_svg(self) -> None:
        admin = _admin_with("products.view")
        product = ProductFactory(photo="", name="Papas Sin Foto")

        response = _login(admin).get(_detail_url(product.pk))
        content = response.content.decode()

        assert "<img" not in content
        assert 'class="h-16 w-16 text-gray-300"' in content


class TestProductDetailNoPrices:
    """The management module never renders prices (ADR 0008)."""

    def test_no_price_related_text_rendered(self) -> None:
        admin = _admin_with("products.view")
        product = ProductFactory(name="Papas Puro Sabor")

        response = _login(admin).get(_detail_url(product.pk))
        content = response.content.decode()
        # Scoped to the screen itself: the shell legitimately contains "$"
        # inside the dialog's Alpine code, so a whole-page scan would no
        # longer say anything about prices.
        screen = page_body(content)

        assert "Precio" not in screen
        assert "$" not in screen


class TestProductDetailActions:
    """Action buttons visibility based on permissions."""

    def test_detail_should_group_edit_and_status_actions_in_right_toolbar(self) -> None:
        admin = _admin_with("products.view", "products.update", "products.deactivate")
        product = ProductFactory()

        content = _login(admin).get(_detail_url(product.pk)).content.decode()

        toolbar_start = content.index('data-product-actions="toolbar"')
        toolbar_end = content.index("</div>", toolbar_start)
        toolbar = content[toolbar_start:toolbar_end]
        title_start = content.index(
            f'<h1 class="text-xl font-semibold text-gray-900">{product.name}'
        )
        title_block = content[title_start:toolbar_start]

        assert "Activo" in title_block
        assert "Activo" not in toolbar
        assert toolbar.index("Editar") < toolbar.index("Desactivar")
        assert "gap-3" in toolbar
        assert "bg-blue-600" in toolbar
        assert "text-red-700" in toolbar
        assert "data-confirm-open" in toolbar

    def test_edit_button_visible_with_products_update(self) -> None:
        admin = _admin_with("products.view", "products.update")
        product = ProductFactory()

        response = _login(admin).get(_detail_url(product.pk))
        content = response.content.decode()

        assert "Editar" in content
        assert reverse("products:update", args=[product.pk]) in content

    def test_edit_button_hidden_without_products_update(self) -> None:
        admin = _admin_with("products.view")
        product = ProductFactory()

        response = _login(admin).get(_detail_url(product.pk))
        content = response.content.decode()

        assert "Editar" not in content

    def test_toggle_button_visible_with_products_deactivate(self) -> None:
        admin = _admin_with("products.view", "products.deactivate")
        product = ProductFactory()

        response = _login(admin).get(_detail_url(product.pk))
        content = response.content.decode()

        assert "Desactivar" in content or "Activar" in content
        assert reverse("products:toggle_status", args=[product.pk]) in content

    def test_toggle_button_hidden_without_products_deactivate(self) -> None:
        admin = _admin_with("products.view")
        product = ProductFactory()

        response = _login(admin).get(_detail_url(product.pk))
        content = response.content.decode()

        assert "Desactivar" not in content
        assert "Activar" not in content


class TestProductDetailNavigation:
    """Back link and list-to-detail link contract."""

    def test_back_link_points_to_admin_list(self) -> None:
        admin = _admin_with("products.view")
        product = ProductFactory()

        response = _login(admin).get(_detail_url(product.pk))
        content = response.content.decode()

        assert reverse("products:admin_list") in content

    def test_detail_accessible_by_direct_url(self) -> None:
        admin = _admin_with("products.view")
        product = ProductFactory()

        response = _login(admin).get(_detail_url(product.pk))

        assert response.status_code == 200


class TestProductDetailSharedModal:
    """The shell always ships one dialog; the screen gates the triggers.

    The dialog moved into ``templates/base.html`` and is no longer included
    per screen, so the invariant is now trigger-gated: a destructive entry
    appears exactly when ``products.deactivate`` is held, and never otherwise.
    """

    def test_detail_renders_no_trigger_without_permission(self) -> None:
        product = ProductFactory(name="Producto Modal")
        url = _detail_url(product.pk)

        without = _login(_admin_with("products.view")).get(url).content.decode()
        assert confirm_trigger_count(without) == 0

        with_permission = (
            _login(_admin_with("products.view", "products.deactivate"))
            .get(url)
            .content.decode()
        )
        assert confirm_trigger_count(with_permission) > 0
        # The dialog is the shell's, so it is there either way.
        assert without.count('id="status-modal"') == 1

    def test_detail_toggle_entry_targets_status_area_and_url(self) -> None:
        admin = _admin_with("products.view", "products.deactivate")
        product = ProductFactory()
        toggle_url = reverse("products:toggle_status", args=[product.pk])

        content = _login(admin).get(_detail_url(product.pk)).content.decode()

        assert 'data-confirm-field-scope="detail"' in content
        assert f'data-confirm-url="{toggle_url}"' in content
        assert 'data-confirm-target="#product-status-area"' in content
        assert content.count(":hx-post") == 1

    def test_detail_ships_exactly_one_shared_dialog_and_no_second_mechanism(
        self,
    ) -> None:
        """The status fragment offers a trigger, so the page must ship the dialog.

        ``_product_detail_status.html`` is shared by the page and by the
        ``scope=detail`` swap, and it renders the Activar/Desactivar trigger
        under the same ``products.deactivate`` gate that decides whether the page
        includes the dialog - so a trigger can never arrive without one. This
        pins both halves of that: one instance, no native confirmation
        reintroduced, and no second copy of the dialog for this screen.
        """
        admin = _admin_with("products.view", "products.deactivate")
        product = ProductFactory(name="Producto Modal")

        content = _login(admin).get(_detail_url(product.pk)).content.decode()

        assert content.count('id="status-modal"') == 1
        assert "hx-confirm" not in content
        assert "window.confirm" not in content
