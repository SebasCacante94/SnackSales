"""Complete the Site icons of an existing Company logo (ADR 0022).

The command is the manual repair door for logos stored before the Site icon
contract. It never changes the logo's version, its dates or the audit trail:
it reads the current master and shape, regenerates the three variants, and
writes their deterministic names only when the identity does not already carry
them. A collision is reported as a command error, never overwritten.
"""

from __future__ import annotations

from argparse import ArgumentParser

from django.core.management.base import BaseCommand, CommandError

from apps.company.backfill import (
    SiteIconBackfill,
    backfill_company_logo_site_icons,
)
from apps.company.exceptions import CompanyLogoSiteIconBackfillError


class Command(BaseCommand):
    """Run the Site icon backfill once, optionally as a simulation."""

    help = (
        "Completa los Site icons (PNG 32, ICO y Apple Touch) de un logo "
        "existente reutilizando su maestro y su forma, sin subir la versión, "
        "sin cambiar las fechas y sin escribir auditoría. Usa nombres "
        "deterministas con el SHA-256 del contenido y nunca sobrescribe un "
        "archivo distinto."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Register the ``--dry-run`` switch."""
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Informa lo que se escribiría sin guardar archivos ni nombres.",
        )

    def handle(
        self,
        *args: object,  # noqa: ARG002 - Django passes positional args; none are defined
        **options: object,
    ) -> None:
        """Run the backfill and report what was found, written and reused."""
        dry_run = bool(options.get("dry_run"))
        try:
            result = backfill_company_logo_site_icons(dry_run=dry_run)
        except CompanyLogoSiteIconBackfillError as exc:
            raise CommandError(str(exc)) from exc

        self.stdout.write(self._summary(result))

    def _summary(self, result: SiteIconBackfill) -> str:
        """Return the Spanish one-block report for one completed run."""
        if result.version is None:
            return "La empresa no tiene logo: no hay Site icons que completar."
        if not result.changed:
            return (
                f"Los Site icons de la versión {result.version} ya estaban "
                "completos; no hubo cambios."
            )
        if result.dry_run:
            return (
                "Simulación: no se escribió ningún archivo. "
                f"La versión {result.version} quedaría completa: "
                f"se escribirían {len(result.would_write)} archivos y "
                f"se reutilizarían {len(result.reused)}."
            )
        return (
            f"Site icons completados para la versión {result.version}. "
            f"Archivos escritos: {len(result.written)}; "
            f"reutilizados: {len(result.reused)}."
        )
