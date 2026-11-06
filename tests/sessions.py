"""Shared test seams for signing in and reading a rendered screen.

Both were hand-rolled per test module and copied verbatim five times over in
``apps/sales/tests``. That is the duplication AGENTS.md section 11 calls out
explicitly: a hand-rolled setup helper repeated across test files becomes a
merge-conflict magnet and, worse, a fifth place to fix when login or the
Application Shell changes.

These live at the repo root's ``tests`` package next to ``markup.py`` rather
than in an app's ``factories.py``, because they are not factories: they assert
on the HTTP boundary rather than building a domain object. ``page_body``
already set that precedent.
"""

from __future__ import annotations

from typing import cast

from django.http import HttpResponse
from django.test import Client as HttpClient
from django.urls import reverse

from apps.accounts.models import User
from tests.markup import page_body

#: The password every User factory builds. Tests sign in with it, so it has to
#: match the factory rather than be chosen per file.
DEFAULT_PASSWORD = "password123"


def signed_in_as(user: User, password: str = DEFAULT_PASSWORD) -> HttpClient:
    """Return an HTTP client authenticated as ``user``.

    The login is asserted rather than assumed: a silent failure would otherwise
    show up as a redirect to the login page and an assertion about a missing
    substring, which reads like a broken screen instead of a broken sign-in.
    """
    http = HttpClient()
    assert http.login(email=user.email, password=password), (
        f"could not sign in as {user.email!r}"
    )
    return http


def screen_markup(response: object) -> str:
    """Return the screen's own markup, without the Application Shell chrome.

    Thin wrapper over ``page_body`` that decodes the response, so a test does
    not have to repeat that pair at every assertion site. Entities are left
    encoded: assertions compare against escaped text, and unescaping would make
    an ``&oacute;`` in the template mismatch a literal ``ó`` in the test.
    """
    content = getattr(response, "content", b"")
    return page_body(content.decode())


def dashboard_response(user: User, query: str = "") -> HttpResponse:
    """GET the Dashboard as ``user``, with ``query`` appended to its URL.

    The Dashboard's HTTP suites each hand-rolled this same two-line wrapper,
    which is the duplication AGENTS.md section 11 calls out: two suites had
    already copied it verbatim, and the ranking suite was about to make it
    three. It returns the response rather than the markup, because callers
    differ: one needs ``screen_markup`` of it, one needs ``response.content``,
    and one needs the client that carried the session.

    Args:
        user: The account to sign in as.
        query: A query string including its leading ``?``, or ``""``.

    Returns:
        The Dashboard's rendered HTTP response.
    """
    http = signed_in_as(user)
    return cast("HttpResponse", http.get(f"{reverse('accounts:dashboard')}{query}"))


def hub_body(user: User) -> str:
    """Return the ``/panel/`` hub's own markup for ``user``.

    The Vendor Home suites all need the same two-step read (sign in, GET the
    hub, keep only ``#main-content``), so the wrapper lives here instead of
    being copied per module - the same reason ``dashboard_response`` does.
    """
    return screen_markup(dashboard_response(user))
