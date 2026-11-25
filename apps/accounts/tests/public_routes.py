"""Shared expectations for the two account boundaries (ADR 0014, ADR 0022).

The technical-superuser boundary and the HTMX login redirect exempt the same
public surface: the six authentication endpoints and the four company brand
assets. The expectations are written out here, independently of the production
set, so an exemption smuggled into it surfaces as an extra and a removed one as
missing. The route walker is shared for the same reason the project shares its
other test seams: two boundaries that walk the resolver should not grow two
copies of the same walk.

Neither module is a fixture: these are plain constants and helpers, so they
live beside the suites rather than in ``conftest.py``.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence

from django.urls.resolvers import URLPattern, URLResolver

#: Path segments for a token-shaped ``password_reset_confirm`` URL. Shared by
#: every boundary test so the reversed URL cannot drift between them.
PASSWORD_RESET_CONFIRM_KWARGS = {"uidb64": "AA", "token": "set-password"}

#: The exact authentication endpoints both boundaries must exempt.
AUTH_EXEMPT_URL_NAMES: frozenset[str] = frozenset(
    {
        "accounts:login",
        "accounts:logout",
        "accounts:password_reset",
        "accounts:password_reset_done",
        "accounts:password_reset_confirm",
        "accounts:password_reset_complete",
    }
)

#: The public brand assets both boundaries must also let through: the
#: versioned display/small logo, the versioned Site icon and the stable
#: favicon routes (ADR 0022) the anonymous login page, the browser tab and the
#: error pages render.
PUBLIC_BRAND_EXEMPT_URL_NAMES: frozenset[str] = frozenset(
    {
        "company:logo",
        "company:site_icon",
        "company:site_icon_current",
        "company:favicon_ico",
    }
)


def iter_routes(
    namespace: str,
    prefix: str,
    patterns: Sequence[URLResolver | URLPattern],
) -> Iterator[tuple[str, str, str]]:
    """Yield ``(namespace, view_name, pattern)`` for every named route.

    The namespace is accumulated from ancestor resolvers: the Admin nests
    child resolvers whose own ``namespace`` is ``None`` but which still resolve
    under ``admin``. A named pattern is yielded with its namespace-qualified
    view name, exactly as ``ResolverMatch.view_name`` reports it.
    """
    for pattern in patterns:
        if isinstance(pattern, URLResolver):
            child_namespace = pattern.namespace or namespace
            child_prefix = f"{child_namespace}:" if child_namespace else ""
            yield from iter_routes(child_namespace, child_prefix, pattern.url_patterns)
        elif isinstance(pattern, URLPattern) and pattern.name:
            yield namespace, f"{prefix}{pattern.name}", str(pattern.pattern)
