"""Unit seams for the shell-wide Sale Cart indicator (UIX-065).

The sidebar renders on every business page. Its badge must be derived from the
session alone, so these tests pin the two facts that matter: the flags describe
the owned cart, and reading them costs no database query.
"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.backends.db import SessionStore
from django.db import connection
from django.http import HttpRequest
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.tests.factories import VendorFactory
from apps.sales.context_processors import sale_cart_indicator
from apps.sales.tests.armed_cart import ArmedSaleCart, arm_sale_cart

pytestmark = [pytest.mark.django_db, pytest.mark.integration]


def _request_for(user: User, *, setup: ArmedSaleCart | None = None) -> HttpRequest:
    """Build a request carrying ``user`` and, optionally, an armed session."""
    request = RequestFactory().get("/")
    request.user = user
    request.session = setup.session if setup is not None else SessionStore()
    return request


class TestSaleCartIndicator:
    """The flags are session-only and describe the owned cart."""

    def test_anonymous_request_should_report_no_cart(self) -> None:
        request = RequestFactory().get("/")
        request.user = AnonymousUser()

        context = sale_cart_indicator(request)

        assert context == {
            "active_sale_cart": False,
            "active_sale_cart_has_items": False,
        }

    def test_authenticated_request_without_cart_should_report_no_cart(self) -> None:
        vendor = VendorFactory()

        context = sale_cart_indicator(_request_for(vendor))

        assert context["active_sale_cart"] is False
        assert context["active_sale_cart_has_items"] is False

    def test_cart_with_items_should_report_both_flags(self) -> None:
        setup = arm_sale_cart()

        context = sale_cart_indicator(_request_for(setup.user, setup=setup))

        assert context["active_sale_cart"] is True
        assert context["active_sale_cart_has_items"] is True

    def test_empty_cart_should_report_the_draft_without_lines(self) -> None:
        setup = arm_sale_cart()
        setup.http.post(reverse("sales:remove_item", args=[setup.product.pk]))

        context = sale_cart_indicator(_request_for(setup.user, setup=setup))

        assert context["active_sale_cart"] is True
        assert context["active_sale_cart_has_items"] is False

    def test_reading_the_indicator_should_not_query_the_database(self) -> None:
        setup = arm_sale_cart()
        request = _request_for(setup.user, setup=setup)
        # Load the session before measuring so the store's own read is not
        # mistaken for the processor's cost.
        assert request.session.get("sale_cart") is not None

        with CaptureQueriesContext(connection) as queries:
            context = sale_cart_indicator(request)

        assert context["active_sale_cart"] is True
        assert len(queries) == 0
