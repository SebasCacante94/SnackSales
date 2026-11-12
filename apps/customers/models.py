"""Client model for SnackSales.

A Client represents a small store or food stall that a Vendor visits on their
route. Each Client is assigned exactly one PriceList, which determines the
prices offered to them during a sale.
"""

from django.db import models

from core.models import UUIDModel


def _join_non_empty(*values: str) -> str:
    """Join display parts with single spaces, dropping blank or padded ones."""
    return " ".join(value.strip() for value in values if value and value.strip())


def _group_digits(value: str) -> str:
    """Group a digit-only string in threes from the right, e.g. ``1.234.567``."""
    groups: list[str] = []
    while value:
        groups.insert(0, value[-3:])
        value = value[:-3]
    return ".".join(groups)


#: Spanish connectors that stay lowercase inside a location name. The first
#: word is always capitalized even when it is a connector ("El Carmen").
_LOCATION_CONNECTORS = frozenset(
    {
        "de",
        "del",
        "la",
        "las",
        "los",
        "el",
        "y",
        "e",
        "o",
        "u",
        "en",
        "por",
        "para",
        "con",
        "sin",
        "al",
    }
)


def _title_case_location(value: str) -> str:
    """Normalize an uppercase DIVIPOLA name to readable Spanish title case.

    The catalog stores municipality and department names in sustained
    uppercase (``SANTA ROSA DE CABAL``). Rendering them as ``str.title()``
    would wrongly capitalize connectors (``Santa Rosa De Cabal``), so the
    Spanish connectors stay lowercase after the first word. Tokens with a
    period (``D.C.``) keep their conventional uppercase spelling.
    """
    words = value.strip().split()
    normalized: list[str] = []
    for index, word in enumerate(words):
        lower = word.lower()
        if "." in word:
            normalized.append(word.upper())
        elif index > 0 and lower in _LOCATION_CONNECTORS:
            normalized.append(lower)
        else:
            normalized.append(lower[:1].upper() + lower[1:])
    return " ".join(normalized)


class Client(UUIDModel):
    """A small store or food stall that receives sales from a Vendor.

    Attributes:
        code: Optional free-form client code. Its format is a pending
            business decision (FR-026); no validation in the MVP.
        business_name: Commercial name of the establishment (e.g. store name).
        first_name: First name of the owner/contact person (required).
        second_name: Second name of the owner/contact person (optional).
        first_last_name: First last name of the owner/contact person (required).
        second_last_name: Second last name of the owner/contact person (optional).
        phone: Optional contact phone number.
        address: Optional physical address or route description.
        municipality: Optional municipality where the client is located.
        department: Optional department (state) where the client is located.
        contact_info: Optional additional contact information (e.g. owner name,
            email, WhatsApp).
        nit: Optional tax identification number (NIT) for Colombian clients.
        is_active: Soft deactivation flag - inactive clients cannot have new
            sales registered against them, but historical data is preserved.
        created_at: Timestamp of client creation.
        price_list: The price list assigned to this client for price resolution.
    """

    code = models.CharField(
        "código",
        max_length=50,
        blank=True,
        default="",
    )
    business_name = models.CharField(
        "nombre comercial",
        max_length=200,
    )
    first_name = models.CharField(
        "primer nombre",
        max_length=100,
    )
    second_name = models.CharField(
        "segundo nombre",
        max_length=100,
        blank=True,
        default="",
    )
    first_last_name = models.CharField(
        "primer apellido",
        max_length=100,
    )
    second_last_name = models.CharField(
        "segundo apellido",
        max_length=100,
        blank=True,
        default="",
    )
    phone = models.CharField(
        "teléfono",
        max_length=30,
        blank=True,
        default="",
    )
    address = models.TextField(
        "dirección",
        blank=True,
        default="",
    )
    municipality = models.CharField(
        "municipio",
        max_length=100,
        blank=True,
        default="",
    )
    department = models.CharField(
        "departamento",
        max_length=100,
        blank=True,
        default="",
    )
    contact_info = models.TextField(
        "info de contacto",
        blank=True,
        default="",
    )
    nit = models.CharField(
        "NIT",
        max_length=30,
        blank=True,
        default="",
    )
    is_active = models.BooleanField(
        "activo",
        default=True,
    )
    created_at = models.DateTimeField(
        "fecha de creación",
        auto_now_add=True,
    )
    price_list = models.ForeignKey(
        "pricing.PriceList",
        on_delete=models.PROTECT,
        related_name="clients",
        verbose_name="lista de precios",
    )

    class Meta:
        """Metadata for the Client model."""

        verbose_name = "cliente"
        verbose_name_plural = "clientes"
        ordering = ["business_name"]

    @property
    def full_name(self) -> str:
        """Return the owner/contact person's full name, without blanks."""
        return _join_non_empty(
            self.first_name,
            self.second_name,
            self.first_last_name,
            self.second_last_name,
        )

    @property
    def short_name(self) -> str:
        """Return the compact owner name for the sale-selection card.

        The Vendor only needs a quick identification cue there, so the first
        name and first last name are enough; the directory card keeps the full
        name (UIX-061).
        """
        return _join_non_empty(self.first_name, self.first_last_name)

    @property
    def display_name(self) -> str:
        """Return the display name for UI (business name or full name fallback)."""
        return self.business_name or self.full_name

    @property
    def municipality_display(self) -> str:
        """Return the municipality in readable Spanish title case."""
        return _title_case_location(self.municipality)

    @property
    def department_display(self) -> str:
        """Return the department in readable Spanish title case."""
        return _title_case_location(self.department)

    @property
    def full_location(self) -> str:
        """Return the readable location, omitting every empty optional part.

        The address and the municipality/department pair are two different
        levels of detail, so they are joined with a middle dot; the
        municipality and department keep the conventional comma. A missing
        part never leaves an orphan separator (``Calle 1 ·``). The
        municipality and department are normalized to Spanish title case so
        the DIVIPOLA uppercase spelling does not shout beside the owner's
        name (UIX-062).
        """
        place = ", ".join(
            part
            for part in (self.municipality_display, self.department_display)
            if part
        )
        address = self.address.strip()
        return " · ".join(part for part in (address, place) if part)

    @property
    def phone_display(self) -> str:
        """Return the phone with a readable space after the country code.

        The stored value stays canonical E.164 for validators and ``tel:``
        links; only the rendered string gains the separator, e.g.
        ``+57 3147162295`` (UIX-061).
        """
        phone = self.phone.strip()
        if phone.startswith("+57"):
            national = phone[3:].lstrip()
            if national:
                return f"+57 {national}"
        return phone

    @property
    def nit_base_display(self) -> str:
        """Return the NIT base grouped for the compact sale card, without DV.

        The verification digit is deliberately omitted here because the sale
        card is an identification cue, not the tax record; the directory card
        uses :attr:`nit_display` with the check digit (UIX-061).
        """
        digits = self.nit.strip()
        if not digits.isdigit() or len(digits) < 2:
            return digits
        return _group_digits(digits[:-1])

    @property
    def nit_display(self) -> str:
        """Return the full NIT grouped for reading, e.g. ``900.123.456-8``."""
        digits = self.nit.strip()
        if not digits.isdigit() or len(digits) < 2:
            return digits
        return f"{_group_digits(digits[:-1])}-{digits[-1]}"

    def __str__(self) -> str:
        """Return the client's display name."""
        return self.display_name
