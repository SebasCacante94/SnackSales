"""Company identity persistence (ADR 0019).

The visible issuer identity is global runtime configuration, not Sale data.
The commercial name lives in deployment configuration (``COMPANY_NAME``); the
logo is a single row - the :class:`CompanyLogo` singleton - plus the retained
version metadata the public view, the cache, the retention prune and the orphan
cleanup read.

``CompanyLogo`` is never created or deleted by a service: a data migration
creates the one row with the fixed UUID, and every write path locks and
updates it. The single-row rule is a database ``CheckConstraint``, not a
convention, so a second row cannot exist even through a direct ORM call. The
current master/display/small file names are the real names returned by the
storage backend, never the names that were requested.

``CompanyLogoVersion`` is retention and cache metadata, not a visible history.
It stores one row per stored version with the unique storage token, the six
real names and ``created_at`` - the deterministic date the 395-day retention
and the public cache are computed from.

The three Site icon name fields accept up to 255 characters. The backfill's
content-addressed names carry the full SHA-256 under the version token and do
not fit ``FileField``'s 100-character default; widening only those three keeps
the real name of every derived variant without changing the core logo fields.

The three Site icon variants (PNG 32, ICO 16/32/48 and Apple Touch 180) are
derived from the same master (ADR 0022). They are written by the same logo
write path, so a logo with the three core variants but no Site icons is a
legacy row: it keeps rendering the logo while the favicon waits for the
backfill. Empty Site icon fields are therefore not a broken logo.
"""

from __future__ import annotations

from uuid import UUID

from django.db import models
from django.utils import timezone

from apps.company.shapes import (
    COMPANY_LOGO_SHAPE_CHOICES,
    DEFAULT_LOGO_SHAPE,
)
from core.models import UUIDModel, generate_uuid7

#: The fixed primary key of the one CompanyLogo row. It is configuration, not
#: a business entity identity: no user, branch or Sale owns it.
COMPANY_LOGO_ID = UUID("00000000-0000-0000-0000-000000000001")


class CompanyLogo(models.Model):
    """The single global logo row.

    Attributes:
        id: The fixed UUID; a ``CheckConstraint`` forbids any other value.
        shape: The server-applied shape; circular while no logo exists.
        version: Monotonic logo version, starting at 0 and never reset. It
            increments on every real logo change, including a removal.
        master: Real storage name of the current 1024 square master, without
            the shape applied.
        display: Real storage name of the current 512 display variant with
            the shape applied.
        small: Real storage name of the current 128 small variant with the
            shape applied.
        site_icon_32: Real storage name of the current 32 square PNG icon.
        site_icon_ico: Real storage name of the current 16/32/48 ICO icon.
        apple_touch_icon: Real storage name of the current 180 Apple Touch
            icon, opaque and without the shape mask.
        updated_at: When the current logo last changed, or ``None`` while no
            logo exists. The actor is recorded in ``AuditLog``.
    """

    id = models.UUIDField(primary_key=True, default=COMPANY_LOGO_ID, editable=False)
    shape = models.CharField(
        "forma",
        max_length=10,
        choices=COMPANY_LOGO_SHAPE_CHOICES,
        default=DEFAULT_LOGO_SHAPE,
    )
    version = models.PositiveIntegerField(
        "versión",
        default=0,
        help_text="Empieza en 0 y solo sube con un cambio real del logo.",
    )
    master = models.FileField(
        "maestro",
        upload_to="company/logo/",
        blank=True,
        default="",
        help_text="Nombre real del maestro de 1024 px, sin forma.",
    )
    display = models.FileField(
        "display",
        upload_to="company/logo/",
        blank=True,
        default="",
        help_text="Nombre real de la variante de 512 px con la forma aplicada.",
    )
    small = models.FileField(
        "small",
        upload_to="company/logo/",
        blank=True,
        default="",
        help_text="Nombre real de la variante de 128 px con la forma aplicada.",
    )
    site_icon_32 = models.FileField(
        "icono de sitio de 32 px",
        upload_to="company/logo/",
        max_length=255,
        blank=True,
        default="",
        help_text="Nombre real del PNG de 32 px con la forma aplicada.",
    )
    site_icon_ico = models.FileField(
        "icono de sitio ICO",
        upload_to="company/logo/",
        max_length=255,
        blank=True,
        default="",
        help_text="Nombre real del ICO de 16, 32 y 48 px con la forma aplicada.",
    )
    apple_touch_icon = models.FileField(
        "icono para iOS",
        upload_to="company/logo/",
        max_length=255,
        blank=True,
        default="",
        help_text="Nombre real del PNG de 180 px, sin forma y sobre blanco.",
    )
    updated_at = models.DateTimeField(
        "fecha de actualización del logo",
        null=True,
        blank=True,
    )

    class Meta:
        """Metadata for the CompanyLogo singleton."""

        verbose_name = "logo de la empresa"
        verbose_name_plural = "logo de la empresa"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(id=COMPANY_LOGO_ID),
                name="company_logo_single_row",
            )
        ]

    def __str__(self) -> str:
        """Return a readable representation of the singleton."""
        return f"Logo de la empresa (versión {self.version})"

    @property
    def has_logo(self) -> bool:
        """Return whether the three core logo variants are present.

        The service writes the three logo files and the three names in one
        transaction, so a partially populated row is not a valid logo and is
        treated as "no logo" by the identity and the views. The derived Site
        icons are checked separately by :attr:`has_site_icons`: a legacy logo
        keeps rendering without them.
        """
        return bool(self.master and self.display and self.small)

    @property
    def has_site_icons(self) -> bool:
        """Return whether all three derived Site icons are present.

        A logo stored before ADR 0022 has no Site icon names and stays a valid
        logo: the favicon falls back to the monogram until the backfill runs.
        The identity only exposes the three versioned URLs when the set is
        complete; the route itself serves whichever stored name the requested
        version row carries.
        """
        return bool(self.site_icon_32 and self.site_icon_ico and self.apple_touch_icon)


class CompanyLogoVersion(UUIDModel):
    """Retention and cache metadata for one stored logo version.

    Attributes:
        version: The stored version number (unique).
        token: The unique UUID directory the attempt wrote under.
        master_name: The real name returned by ``storage.save()``.
        display_name: The real name returned by ``storage.save()``.
        small_name: The real name returned by ``storage.save()``.
        site_icon_32_name: The real name of the 32 square PNG, or ``""`` for a
            version stored before ADR 0022.
        site_icon_ico_name: The real name of the multi-size ICO, or ``""``.
        apple_touch_icon_name: The real name of the 180 Apple Touch icon, or
            ``""``.
        created_at: The deterministic date of the version; source of the
            retention threshold and of the public cache lifetime.
    """

    version = models.PositiveIntegerField("versión", unique=True)
    token = models.UUIDField(
        "token",
        unique=True,
        default=generate_uuid7,
        editable=False,
    )
    master_name = models.TextField("nombre real del maestro")
    display_name = models.TextField("nombre real del display")
    small_name = models.TextField("nombre real del small")
    site_icon_32_name = models.TextField(
        "nombre real del icono de sitio de 32 px",
        blank=True,
        default="",
    )
    site_icon_ico_name = models.TextField(
        "nombre real del icono de sitio ICO",
        blank=True,
        default="",
    )
    apple_touch_icon_name = models.TextField(
        "nombre real del icono para iOS",
        blank=True,
        default="",
    )
    created_at = models.DateTimeField(
        "fecha de creación",
        default=timezone.now,
    )

    class Meta:
        """Metadata for the version rows."""

        verbose_name = "versión del logo de la empresa"
        verbose_name_plural = "versiones del logo de la empresa"
        ordering = ["version"]

    def __str__(self) -> str:
        """Return the version and its storage token."""
        return f"Versión {self.version} ({self.token})"
