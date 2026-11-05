"""Delete resolved confirmation attempts whose retention window elapsed.

The command is the operational entry point for the policy documented in ADR
0017: it deletes only acknowledged confirmations older than 90 days and failed
attempts older than one year. Pending and confirmed-unacknowledged attempts are
never deleted, and no Sale, SaleItem, Receipt or AuditLog row is touched. It is
safe to schedule and safe to run repeatedly.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.sales.services import purge_confirmation_attempts


class Command(BaseCommand):
    """Run the confirmation-attempt cleanup once."""

    help = (
        "Elimina los intentos de confirmación que ya cumplieron su retención: "
        "confirmados y reconocidos hace 90 días, o fallidos hace un año."
    )

    # Django passes positional args and parsed options to every command; this
    # one defines none.
    def handle(self, *args: object, **options: object) -> None:  # noqa: ARG002
        """Delete the elapsed attempts and report how many were removed."""
        deleted = purge_confirmation_attempts()
        self.stdout.write(f"Intentos de confirmación eliminados: {deleted}")
