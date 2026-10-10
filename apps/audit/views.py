"""Views for the audit domain.

The "Auditoría" screen is a read-only query surface inside the
Application Shell (ADR 0012): an immutable table of ``AuditLog`` rows.
The view never writes - ``AuditLog`` keeps its single write gate
(``apps.audit.services.log_action``) and its immutability (ADR 0002).
"""

from __future__ import annotations

from typing import Any, cast

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils.decorators import method_decorator
from django.views import View

from apps.accounts.models import User
from apps.accounts.navigation import sidebar_groups_for
from apps.accounts.permissions import ViewDecorator, require_catalog_permission
from apps.audit.models import AuditLog

AUDIT_LIST_PERMISSION: list[ViewDecorator] = [
    login_required(login_url="accounts:login"),
    require_catalog_permission("audit.view"),
]


@method_decorator(AUDIT_LIST_PERMISSION, name="dispatch")
class AuditListView(View):
    """Read-only "Auditoría" list in the Application Shell.

    Gated on the ``audit.view`` catalog codename on every request - the
    backend is the barrier, hiding the sidebar item is never a security
    control. The screen declares ``active_nav = "audit:list"`` so the
    sidebar entry is highlighted by exact ``data-nav-name`` match.

    This is the tracer-bullet version: it renders the six agreed columns
    from the raw stored ``AuditLog`` fields. Readable entity resolution,
    label mapping, filters and pagination arrive in their own tickets.
    """

    def get(self, request: HttpRequest) -> HttpResponse:
        """Render the read-only audit query screen."""
        user = cast(User, request.user)
        context: dict[str, Any] = {
            "sidebar_nav": sidebar_groups_for(user),
            "active_nav": "audit:list",
            "page_title": "Auditoría",
            "logs": AuditLog.objects.select_related("user"),
        }
        return render(request, "audit/audit_list.html", context)
