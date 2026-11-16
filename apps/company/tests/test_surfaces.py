"""Integration tests for the company identity surfaces.

Ticket 01 makes the configured commercial name the visible identity of the
shell, the standalone authentication pages, the reset email and the receipt.
The logo is deliberately out of this ticket: without one these surfaces show
the name alone, and the shell shows its initial in the 40 px fallback circle.
No template may read ``COMPANY_NAME`` directly, and no template may keep the
technical project name as visible branding.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, cast

import pytest
from django.conf import settings
from django.core import mail
from django.http import HttpRequest
from django.test import Client, override_settings
from django.urls import reverse
from django.utils.html import escape

from apps.accounts.admin_site import SnackSalesAdminSite
from apps.accounts.models import User
from apps.accounts.tests.factories import (
    AdministratorFactory,
    UserFactory,
    VendorFactory,
)
from apps.company.context_processors import company_identity_context
from apps.company.identity import CompanyIdentity, company_identity
from apps.company.services import set_company_logo
from apps.company.tests.images import logo_upload
from apps.sales.cart_recovery import SALE_CART_RECOVERY_STORAGE_PREFIX
from apps.sales.tests.sale_setup import registered_sale_for
from config.admin import SnackSalesAdminConfig
from core.exceptions import SnackSalesError
from tests.markup import heading_text, sidebar_markup
from tests.sessions import signed_in_as

pytestmark = pytest.mark.django_db

COMPANY_NAME = "Snacho's"
ESCAPED_COMPANY_NAME = escape(COMPANY_NAME)
TEMPLATES_DIR = Path(settings.BASE_DIR) / "templates"


def _template_files() -> list[Path]:
    """Return every template file the project ships."""
    return sorted(
        path for path in TEMPLATES_DIR.rglob("*") if path.suffix in {".html", ".txt"}
    )


def _public_pages() -> list[tuple[str, str]]:
    """Return each standalone authentication screen and its page heading."""
    return [
        (reverse("accounts:login"), "Iniciar sesión"),
        (reverse("accounts:password_reset"), "Restablecer contraseña"),
        (reverse("accounts:password_reset_done"), "Correo enviado"),
        (reverse("accounts:password_reset_complete"), "Contraseña restablecida"),
    ]


class TestCompanyIdentityContext:
    """The context processor is the only template input for the identity."""

    def test_when_rendered_should_expose_the_composed_identity(self) -> None:
        context = company_identity_context(HttpRequest())

        assert isinstance(context["company"], CompanyIdentity)
        assert context["company"].name == company_identity().name

    def test_when_composed_should_read_the_singleton_once(
        self, django_assert_num_queries: Any
    ) -> None:
        with django_assert_num_queries(1):
            company_identity_context(HttpRequest())


class TestTemplateInventory:
    """The visible brand lives in one composition point, never in a template."""

    def test_when_sweeping_templates_should_not_find_the_technical_name(self) -> None:
        offending = [
            path
            for path in _template_files()
            if "SnackSales" in path.read_text(encoding="utf-8")
        ]

        assert offending == []

    def test_when_sweeping_templates_should_not_read_company_name_setting(
        self,
    ) -> None:
        offending = [
            path
            for path in _template_files()
            if "COMPANY_NAME" in path.read_text(encoding="utf-8")
        ]

        assert offending == []

    def test_when_inspecting_shell_titles_should_find_only_the_page_label(
        self,
    ) -> None:
        """The 42 shell title blocks carry their label; base adds the brand."""
        title_blocks = 0
        for path in sorted(TEMPLATES_DIR.rglob("*.html")):
            text = path.read_text(encoding="utf-8")
            for content in re.findall(
                r"{% block title %}(.*?){% endblock %}", text, re.DOTALL
            ):
                title_blocks += 1
                assert "SnackSales" not in content
                assert "company.name" not in content

        assert title_blocks == 43  # 42 shell screens plus base.html

    def test_when_inspecting_base_should_compose_the_name_in_title_and_fallbacks(
        self,
    ) -> None:
        base = (TEMPLATES_DIR / "base.html").read_text(encoding="utf-8")

        assert (
            "<title>{% block title %}Inicio{% endblock %} - {{ company.name }}</title>"
            in base
        )
        assert "{{ page_title|default:company.name }}" in base
        assert 'data-page-title="{{ page_title|default:company.name }}"' in base

    @pytest.mark.parametrize(
        "relative_path",
        [
            "accounts/password_reset_email.html",
            "accounts/password_reset_subject.txt",
            "sales/partials/receipt_body.html",
            "components/sidebar.html",
            "components/company_identity.html",
        ],
    )
    def test_when_inspecting_brand_surfaces_should_read_company_name(
        self, relative_path: str
    ) -> None:
        text = (TEMPLATES_DIR / relative_path).read_text(encoding="utf-8")

        assert "{{ company.name }}" in text
        assert "SnackSales" not in text


class TestTechnicalIdentifiers:
    """The technical project name is not the commercial identity (ADR 0019)."""

    def test_when_the_identity_is_rendered_should_keep_technical_names(self) -> None:
        assert SnackSalesError.__name__ == "SnackSalesError"
        assert SnackSalesAdminSite.__name__ == "SnackSalesAdminSite"
        assert SnackSalesAdminConfig.__name__ == "SnackSalesAdminConfig"
        assert SALE_CART_RECOVERY_STORAGE_PREFIX == "snacksales.sale-cart-recovery"
        assert "snacksales" in settings.DEFAULT_FROM_EMAIL
        assert 'name = "snacksales"' in (
            Path(settings.BASE_DIR) / "pyproject.toml"
        ).read_text(encoding="utf-8")


class TestPublicAuthenticationPages:
    """The login and four reset screens show the current name, never a logo."""

    @pytest.mark.parametrize(("url", "heading"), _public_pages())
    def test_when_rendered_should_show_the_name_and_the_page_action(
        self, url: str, heading: str
    ) -> None:
        with override_settings(COMPANY_NAME=COMPANY_NAME):
            response = Client().get(url)

        html = response.content.decode()
        assert response.status_code == 200
        assert ESCAPED_COMPANY_NAME in html
        assert "SnackSales" not in html
        assert f"<title>{heading} - {ESCAPED_COMPANY_NAME}</title>" in html
        assert heading in heading_text(html)
        assert "Snacho" not in heading_text(html)

    def test_when_the_reset_link_is_invalid_should_still_show_the_identity(
        self,
    ) -> None:
        url = reverse(
            "accounts:password_reset_confirm",
            kwargs={"uidb64": "invalid", "token": "invalid"},
        )
        with override_settings(COMPANY_NAME=COMPANY_NAME):
            response = Client().get(url)

        html = response.content.decode()
        assert response.status_code == 200
        assert ESCAPED_COMPANY_NAME in html
        assert "SnackSales" not in html
        assert f"<title>Nueva contraseña - {ESCAPED_COMPANY_NAME}</title>" in html
        assert "Establezca su nueva contraseña" in heading_text(html)


class TestShellIdentity:
    """Sidebar, header fallbacks and title composition for both roles."""

    def test_when_admin_opens_a_screen_should_compose_the_title(self) -> None:
        admin = cast(User, AdministratorFactory())
        with override_settings(COMPANY_NAME=COMPANY_NAME):
            response = signed_in_as(admin).get(reverse("audit:list"))

        html = response.content.decode()
        assert response.status_code == 200
        assert f"<title>Auditoría - {ESCAPED_COMPANY_NAME}</title>" in html
        assert "SnackSales" not in html

    def test_when_vendor_opens_the_home_should_use_the_company_name(
        self,
    ) -> None:
        vendor = cast(User, VendorFactory())
        with override_settings(COMPANY_NAME=COMPANY_NAME):
            response = signed_in_as(vendor).get(reverse("accounts:dashboard"))

        html = response.content.decode()
        assert response.status_code == 200
        assert f"<title>Inicio - {ESCAPED_COMPANY_NAME}</title>" in html
        assert ESCAPED_COMPANY_NAME in html
        assert "SnackSales" not in html

    def test_when_sidebar_renders_should_show_the_name_and_the_initial_circle(
        self,
    ) -> None:
        vendor = cast(User, VendorFactory())
        with override_settings(COMPANY_NAME=COMPANY_NAME):
            html = (
                signed_in_as(vendor).get(reverse("accounts:dashboard")).content.decode()
            )

        sidebar = sidebar_markup(html)
        assert ESCAPED_COMPANY_NAME in sidebar
        assert f'title="{ESCAPED_COMPANY_NAME}"' in sidebar
        assert 'id="sidebar-brand-short"' not in sidebar
        assert re.search(r"rounded-full[^>]*>\s*S\s*</span>", sidebar, re.DOTALL)


class TestLogoSurfaces:
    """A stored logo replaces the initial on the shell and the login block."""

    def test_when_logo_exists_should_render_it_in_the_sidebar(
        self, media_root: Path
    ) -> None:
        del media_root
        admin = cast(User, AdministratorFactory())
        logo = set_company_logo(actor=admin, image=logo_upload(size=1024))
        vendor = cast(User, VendorFactory())

        with override_settings(COMPANY_NAME=COMPANY_NAME):
            response = signed_in_as(vendor).get(reverse("accounts:dashboard"))

        sidebar = sidebar_markup(response.content.decode())
        assert response.status_code == 200
        assert f'src="/empresa/logo/{logo.version}/small/"' in sidebar
        assert 'alt=""' in sidebar
        assert "onerror=" in sidebar
        assert ESCAPED_COMPANY_NAME in sidebar

    def test_when_logo_exists_should_render_it_on_the_login_page(
        self, media_root: Path
    ) -> None:
        del media_root
        admin = cast(User, AdministratorFactory())
        logo = set_company_logo(actor=admin, image=logo_upload(size=1024))

        with override_settings(COMPANY_NAME=COMPANY_NAME):
            response = Client().get(reverse("accounts:login"))

        html = response.content.decode()
        assert response.status_code == 200
        assert f'src="/empresa/logo/{logo.version}/small/"' in html
        assert 'class="mx-auto mb-2 h-14 w-14 object-cover"' in html
        assert ESCAPED_COMPANY_NAME in html

    def test_when_no_logo_should_keep_the_initial_circle_in_the_sidebar(
        self,
    ) -> None:
        vendor = cast(User, VendorFactory())

        with override_settings(COMPANY_NAME=COMPANY_NAME):
            response = signed_in_as(vendor).get(reverse("accounts:dashboard"))

        sidebar = sidebar_markup(response.content.decode())
        assert "/empresa/logo/" not in sidebar
        assert "rounded-full" in sidebar
        assert re.search(r"rounded-full[^>]*>\s*S\s*</span>", sidebar, re.DOTALL)

    def test_when_no_logo_should_show_only_the_name_on_login(self) -> None:
        with override_settings(COMPANY_NAME=COMPANY_NAME):
            response = Client().get(reverse("accounts:login"))

        html = response.content.decode()
        block = html.split("data-company-identity", 1)[1].split("</div>", 1)[0]
        assert "<img" not in block
        assert ESCAPED_COMPANY_NAME in block


class TestReceiptIdentity:
    """The receipt body reads the current identity, not a frozen Sale copy."""

    def test_when_vendor_opens_the_receipt_should_show_the_company_name(
        self,
    ) -> None:
        vendor = cast(User, VendorFactory())
        sale = registered_sale_for(vendor)
        with override_settings(COMPANY_NAME=COMPANY_NAME):
            response = signed_in_as(vendor).get(
                reverse("sales:receipt", args=[sale.pk])
            )

        html = response.content.decode()
        assert response.status_code == 200
        assert ESCAPED_COMPANY_NAME in html
        assert "SnackSales" not in html
        assert "Comprobante de venta" in html


class TestPasswordResetEmail:
    """The subject and body carry the current commercial name."""

    def test_when_requested_should_not_use_the_technical_project_name(self) -> None:
        user = cast(User, UserFactory(email="vendor@example.com"))

        with override_settings(COMPANY_NAME=COMPANY_NAME):
            response = Client().post(
                reverse("accounts:password_reset"), {"email": user.email}
            )

        assert response.status_code == 302
        assert len(mail.outbox) == 1
        message = mail.outbox[0]
        assert COMPANY_NAME in message.subject
        assert COMPANY_NAME in message.body
        assert "SnackSales" not in message.subject
        assert "SnackSales" not in message.body
