"""Delete token directories no stored logo version references (ADR 0019).

A database failure after the three variants were written leaves their token
directory orphaned: no version row points at it, so its files are invisible to
the application. This manual recovery command is the only door that removes
them. It is not scheduled, it never prunes a version inside its retention
window, and it refuses to delete anything when the storage cannot list its
contents or when the stored references cannot be verified.
"""

from __future__ import annotations

from argparse import ArgumentParser

from django.core.management.base import BaseCommand, CommandError

from apps.company.exceptions import CompanyLogoOrphanCleanupError
from apps.company.pruning import cleanup_company_logo_orphans


class Command(BaseCommand):
    """Run the orphan cleanup once, optionally as a simulation."""

    help = (
        "Elimina los directorios de logo que ninguna versión referencia. "
        "Requiere poder listar el almacenamiento; conserva la versión vigente "
        "y todas las versiones referenciadas."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Register the ``--dry-run`` switch."""
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Informa los tokens huérfanos sin eliminarlos.",
        )

    def handle(
        self,
        *args: object,  # noqa: ARG002 - Django passes positional args; none are defined
        **options: object,
    ) -> None:
        """Run the cleanup and report what was found and deleted."""
        dry_run = bool(options.get("dry_run"))
        try:
            result = cleanup_company_logo_orphans(dry_run=dry_run)
        except CompanyLogoOrphanCleanupError as exc:
            raise CommandError(str(exc)) from exc

        if result.dry_run:
            self.stdout.write(
                "Simulación: no se eliminó ningún archivo. "
                f"Tokens huérfanos encontrados: {len(result.orphans)}"
            )
        else:
            self.stdout.write(f"Tokens huérfanos eliminados: {len(result.deleted)}")
        if result.failed:
            self.stderr.write("No se pudieron eliminar: " + ", ".join(result.failed))
        self.stdout.write(f"Tokens referenciados conservados: {len(result.kept)}")
