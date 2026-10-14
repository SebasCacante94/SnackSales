"""Shared helper for exercising Admin/model hooks with a bound request.

Both ``test_admin.py`` and ``test_admin_access.py`` need a bare ``HttpRequest``
whose ``user`` is a specific principal (a superuser, a non-superuser
Administrator, an inactive account, an anonymous request). Keeping one
definition here avoids the copy-pasted ``_request_for()`` helper that
AGENTS.md section 11 rejects; it is a parameterized creator, so it lives in a
plain helper module rather than ``conftest.py`` (reserved for genuinely shared
unmodified objects).
"""

from typing import Any

from django.http import HttpRequest


def request_for(user: Any) -> HttpRequest:
    """Return a bare HttpRequest bound to ``user`` for exercising hooks."""
    request = HttpRequest()
    request.user = user
    return request
