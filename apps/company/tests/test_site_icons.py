"""Site icon generation, identity and link surfaces (ADR 0022, ticket 02).

The Site icon is derived from the Company logo by the logo's own write path.
These tests pin the external contract: the six stored files, the three variant
compositions, the identity URLs, and the link tags the shell and the public
authentication pages render. The versioned HTTP route has its own suite in
``test_site_icon_views.py``.
"""

from __future__ import annotations

from io import BytesIO
from typing import Any

import pytest
from django.core.files.storage import default_storage
from django.db import connection
from django.test import Client, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from PIL import Image, ImageChops

from apps.company.identity import company_identity
from apps.company.models import COMPANY_LOGO_ID, CompanyLogo, CompanyLogoVersion
from apps.company.services import change_company_logo_shape, remove_company_logo
from apps.company.shapes import LogoShape
from apps.company.tests.images import (
    alpha_at,
    ico_frame,
    stored_bytes,
    stored_image,
)
from apps.company.tests.support import administrator, stored_logo, vendor
from tests.sessions import signed_in_as

pytestmark = pytest.mark.django_db

COMPANY_NAME = "Snacho's"


class TestSiteIconGeneration:
    """The three variants are generated in memory by the logo write path."""

    def test_when_logo_is_saved_should_store_the_three_site_icons(self) -> None:
        logo = stored_logo(shape="circle")

        assert logo.site_icon_32.name
        assert logo.site_icon_ico.name
        assert logo.apple_touch_icon.name
        assert logo.has_site_icons is True

        stored = Image.open(BytesIO(stored_bytes(logo.site_icon_32.name)))
        apple = stored_image(logo.apple_touch_icon.name)
        assert stored.format == "PNG"
        assert stored.size == (32, 32)
        assert stored.mode == "RGBA"
        assert apple.format == "PNG"
        assert apple.size == (180, 180)
        assert apple.mode == "RGB"

    @pytest.mark.parametrize(
        ("shape", "expected_corner"),
        [("square", 255), ("rounded", 0), ("circle", 0)],
    )
    def test_when_shape_is_applied_should_mask_the_32_png(
        self, shape: LogoShape, expected_corner: int
    ) -> None:
        logo = stored_logo(shape=shape)

        site_icon = stored_image(logo.site_icon_32.name)

        assert alpha_at(site_icon, (0, 0)) == expected_corner
        assert alpha_at(site_icon, (16, 16)) == 255

    def test_when_circle_should_mask_each_ico_frame_at_its_own_size(self) -> None:
        logo = stored_logo(shape="circle")
        data = stored_bytes(logo.site_icon_ico.name)

        ico = Image.open(BytesIO(data))
        assert ico.format == "ICO"
        assert ico.info["sizes"] == {(16, 16), (32, 32), (48, 48)}
        for size in (16, 32, 48):
            frame = ico_frame(data, size)
            assert frame.size == (size, size)
            assert alpha_at(frame, (0, 0)) == 0
            assert alpha_at(frame, (size // 2, size // 2)) == 255

    def test_when_square_should_keep_every_ico_frame_opaque(self) -> None:
        logo = stored_logo(shape="square")
        data = stored_bytes(logo.site_icon_ico.name)

        for size in (16, 32, 48):
            frame = ico_frame(data, size)
            assert alpha_at(frame, (0, 0)) == 255

    def test_apple_touch_should_use_the_unshaped_master_at_80_on_white(
        self,
    ) -> None:
        logo = stored_logo(shape="circle")

        apple = stored_image(logo.apple_touch_icon.name).convert("RGB")

        assert apple.size == (180, 180)
        # 144 px of content centered in 180 px: the 18 px frame stays white.
        non_white = ImageChops.difference(
            apple,
            Image.new("RGB", (180, 180), (255, 255, 255)),
        )
        assert non_white.getbbox() == (18, 18, 162, 162)
        assert apple.getpixel((0, 0)) == (255, 255, 255)
        assert apple.getpixel((90, 90)) == (30, 100, 200)
        # The content keeps the unshaped master: a circular logo still covers
        # the content-area corners because iOS applies its own mask.
        assert apple.getpixel((18, 18)) == (30, 100, 200)
        assert apple.getpixel((161, 161)) == (30, 100, 200)

    def test_when_shape_changes_should_regenerate_the_site_icons(self) -> None:
        admin = administrator()
        first = stored_logo(shape="circle")
        first_names = (first.site_icon_32.name, first.site_icon_ico.name)

        result = change_company_logo_shape(
            actor=admin,
            shape="square",
            expected_version=1,
        )
        changed = result.logo
        changed.refresh_from_db()

        assert (
            changed.site_icon_32.name,
            changed.site_icon_ico.name,
        ) != first_names
        assert alpha_at(stored_image(changed.site_icon_32.name), (0, 0)) == 255
        assert alpha_at(stored_image(first.site_icon_32.name), (0, 0)) == 0
        assert default_storage.exists(first.site_icon_ico.name)

    def test_when_logo_is_removed_should_clear_the_site_icon_fields(self) -> None:
        logo = stored_logo()
        names = (
            logo.site_icon_32.name,
            logo.site_icon_ico.name,
            logo.apple_touch_icon.name,
        )

        result = remove_company_logo(actor=administrator())
        removed = result.logo
        removed.refresh_from_db()

        assert removed.has_site_icons is False
        assert (
            removed.site_icon_32.name,
            removed.site_icon_ico.name,
            removed.apple_touch_icon.name,
        ) == ("", "", "")
        for name in names:
            assert default_storage.exists(name)


class TestSiteIconIdentity:
    """The composed identity carries the three versioned URLs or none."""

    def test_when_logo_has_site_icons_should_expose_the_three_urls(self) -> None:
        logo = stored_logo()

        identity = company_identity()

        assert identity.has_logo is True
        assert identity.has_site_icons is True
        assert identity.version == logo.version == 1
        assert identity.site_icon_32_url == reverse("company:site_icon", args=[1, "32"])
        assert identity.site_icon_ico_url == reverse(
            "company:site_icon", args=[1, "ico"]
        )
        assert identity.apple_touch_icon_url == reverse(
            "company:site_icon", args=[1, "apple"]
        )
        assert identity.site_icon_32_href == identity.site_icon_32_url
        assert identity.site_icon_ico_href == identity.site_icon_ico_url
        assert identity.apple_touch_icon_href == identity.apple_touch_icon_url

    def test_when_logo_predates_site_icons_should_expose_no_urls(self) -> None:
        """A legacy logo keeps rendering; the favicon waits for the backfill."""
        stored_logo()
        CompanyLogo.objects.filter(pk=COMPANY_LOGO_ID).update(
            site_icon_32="",
            site_icon_ico="",
            apple_touch_icon="",
        )
        CompanyLogoVersion.objects.filter(version=1).update(
            site_icon_32_name="",
            site_icon_ico_name="",
            apple_touch_icon_name="",
        )

        identity = company_identity()

        assert identity.has_logo is True
        assert identity.has_site_icons is False
        assert identity.site_icon_32_url is None
        assert identity.site_icon_ico_url is None
        assert identity.apple_touch_icon_url is None
        assert identity.site_icon_32_href == reverse(
            "company:site_icon_current", args=["32"]
        )
        assert identity.site_icon_ico_href == reverse(
            "company:site_icon_current", args=["ico"]
        )
        assert identity.apple_touch_icon_href == reverse(
            "company:site_icon_current", args=["apple"]
        )

    def test_when_no_logo_should_expose_no_site_icon_urls(self) -> None:
        identity = company_identity()

        assert identity.has_site_icons is False
        assert identity.site_icon_32_url is None
        assert identity.site_icon_ico_url is None
        assert identity.apple_touch_icon_url is None
        assert identity.site_icon_32_href == reverse(
            "company:site_icon_current", args=["32"]
        )
        assert identity.site_icon_ico_href == reverse(
            "company:site_icon_current", args=["ico"]
        )
        assert identity.apple_touch_icon_href == reverse(
            "company:site_icon_current", args=["apple"]
        )

    def test_when_site_icons_exist_should_still_read_the_singleton_once(
        self, django_assert_num_queries: Any
    ) -> None:
        stored_logo()

        with django_assert_num_queries(1):
            identity = company_identity()

        assert identity.has_site_icons is True


def _site_icon_link_markup() -> tuple[str, str, str]:
    """Return the three expected link tags of version 1."""
    return (
        (
            '<link rel="icon" type="image/png" sizes="32x32" '
            f'href="{reverse("company:site_icon", args=[1, "32"])}">'
        ),
        (
            '<link rel="icon" type="image/x-icon" sizes="16x16 32x32 48x48" '
            f'href="{reverse("company:site_icon", args=[1, "ico"])}">'
        ),
        (
            '<link rel="apple-touch-icon" sizes="180x180" '
            f'href="{reverse("company:site_icon", args=[1, "apple"])}">'
        ),
    )


def _stable_site_icon_link_markup() -> tuple[str, str, str]:
    """Return the three stable links used while no versioned icon exists."""
    return (
        (
            '<link rel="icon" type="image/png" sizes="32x32" '
            f'href="{reverse("company:site_icon_current", args=["32"])}">'
        ),
        (
            '<link rel="icon" type="image/x-icon" sizes="16x16 32x32 48x48" '
            f'href="{reverse("company:site_icon_current", args=["ico"])}">'
        ),
        (
            '<link rel="apple-touch-icon" sizes="180x180" '
            f'href="{reverse("company:site_icon_current", args=["apple"])}">'
        ),
    )


def _standalone_pages() -> list[str]:
    """Return the login and the four password-reset screens."""
    return [
        reverse("accounts:login"),
        reverse("accounts:password_reset"),
        reverse("accounts:password_reset_done"),
        reverse(
            "accounts:password_reset_confirm",
            kwargs={"uidb64": "invalid", "token": "invalid"},
        ),
        reverse("accounts:password_reset_complete"),
    ]


def _rendered_query_count(http: Client, url: str) -> int:
    """Return how many statements one already-authenticated GET runs."""
    with CaptureQueriesContext(connection) as queries:
        response = http.get(url)
    assert response.status_code == 200
    return len(queries.captured_queries)


class TestSiteIconLinkTags:
    """The shell and the public authentication screens link the site icon."""

    def test_when_shell_renders_should_link_the_three_versioned_icons(self) -> None:
        stored_logo()

        with override_settings(COMPANY_NAME=COMPANY_NAME):
            response = signed_in_as(vendor()).get(reverse("accounts:dashboard"))

        html = response.content.decode()
        assert response.status_code == 200
        for link in _site_icon_link_markup():
            assert link in html

    @pytest.mark.parametrize("url", _standalone_pages())
    def test_when_public_page_renders_should_link_the_three_icons(
        self, url: str
    ) -> None:
        stored_logo()

        with override_settings(COMPANY_NAME=COMPANY_NAME):
            response = Client().get(url)

        html = response.content.decode()
        assert response.status_code == 200
        for link in _site_icon_link_markup():
            assert link in html

    @pytest.mark.parametrize("url", _standalone_pages())
    def test_when_site_icons_are_added_should_not_add_a_query_to_public_pages(
        self, url: str
    ) -> None:
        without_icons = _rendered_query_count(Client(), url)
        stored_logo()

        with_icons = _rendered_query_count(Client(), url)

        assert with_icons == without_icons

    def test_when_site_icons_are_added_should_not_add_a_query_to_the_shell(
        self,
    ) -> None:
        vendor_actor = vendor()
        dashboard = reverse("accounts:dashboard")
        without_icons = _rendered_query_count(signed_in_as(vendor_actor), dashboard)
        stored_logo()

        with_icons = _rendered_query_count(signed_in_as(vendor_actor), dashboard)

        assert with_icons == without_icons

    def test_when_no_logo_should_render_the_stable_monogram_links(self) -> None:
        with override_settings(COMPANY_NAME=COMPANY_NAME):
            response = Client().get(reverse("accounts:login"))

        html = response.content.decode()
        for link in _stable_site_icon_link_markup():
            assert link in html
        assert reverse("company:site_icon", args=[1, "32"]) not in html

    def test_when_logo_predates_site_icons_should_render_the_stable_links(
        self,
    ) -> None:
        stored_logo()
        CompanyLogo.objects.filter(pk=COMPANY_LOGO_ID).update(
            site_icon_32="",
            site_icon_ico="",
            apple_touch_icon="",
        )

        with override_settings(COMPANY_NAME=COMPANY_NAME):
            response = Client().get(reverse("accounts:login"))

        html = response.content.decode()
        for link in _stable_site_icon_link_markup():
            assert link in html
        assert reverse("company:site_icon", args=[1, "32"]) not in html

    def test_when_versioned_icons_exist_should_prefer_them_over_the_stable_route(
        self,
    ) -> None:
        stored_logo()

        with override_settings(COMPANY_NAME=COMPANY_NAME):
            response = Client().get(reverse("accounts:login"))

        html = response.content.decode()
        for link in _site_icon_link_markup():
            assert link in html
        assert reverse("company:site_icon_current", args=["32"]) not in html
