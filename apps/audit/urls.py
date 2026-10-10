"""URL configuration for the audit application.

Single read-only route (ADR 0012): ``audit:list`` at ``/auditoria/``
(English URL name, Spanish path, as in the sibling modules). There is no
create, edit, delete or per-event detail route - an audit event is one
row, so its "detail" is an inline expansion of that row, not a page.
"""

from django.urls import path

from apps.audit import views

app_name = "audit"

urlpatterns = [
    path("auditoria/", views.AuditListView.as_view(), name="list"),
]
