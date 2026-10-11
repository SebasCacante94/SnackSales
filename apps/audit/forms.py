"""Forms for the read-only "Auditoría" query screen (ADR 0012).

Presentation-layer form that validates the shape of a query, never a write:
the two date rules the screen may not cross - a date after today, and a
range that runs backwards - are validated here once, as properties of the
query the form represents. The immutable ``AuditLog`` (ADR 0002) has no
model form because no screen ever edits a row.

Ticket 02 added the date range; Ticket 03 adds the actor, module, action,
values and text-search filters. The module and action selects are built from
authoritative constants - the five surfaces the spec fixes, and
``AuditLog.Action.choices`` - so the screen never invents a "semantic vs
field" taxonomy: the only shape axis missing from the neutral options is
"no filter". The current-month default is deliberately not enforced here: the
view decides what a bare URL means (its default-range state) and binds this
form with those dates, so the form only ever validates what was *submitted*.
"""

from __future__ import annotations

from typing import Any

from django import forms
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.models import AuditLog

#: The one wording for a reversed range, shared verbatim with the sales
#: surfaces: a user moving between screens never reads two translations of
#: the same mistake. Attached to the field the user has to fix, so it
#: renders inline next to the picker it describes.
INVERTED_RANGE_ERROR = "La fecha inicial no puede ser posterior a la fecha final."

#: The one wording for a date past today: an audit event cannot exist in the
#: future, so neither may the range offered to describe one. The picker's
#: ``max`` bound is the front of this rule; ``clean`` below is what a request
#: that ignored the bound still meets.
FUTURE_DATE_ERROR = "La fecha no puede ser posterior a hoy."

#: The single source of the module filter: the five administrator surfaces and
#: the stored ``entity_type`` values that belong to each. There is no
#: "Sistema/otros" option in the MVP - a row whose actor is null still has a
#: module, so it is never orphaned out of the filter.
MODULE_ENTITY_TYPES: dict[str, tuple[str, ...]] = {
    "users": ("accounts.user",),
    "clients": ("customers.client",),
    "products": ("products.product",),
    "price_lists": ("pricing.pricelist", "pricing.pricelistitem"),
    "sales": ("sales.sale",),
}

AUDIT_MODULE_CHOICES: list[tuple[str, str]] = [
    ("", "Todos"),
    ("users", "Usuarios"),
    ("clients", "Clientes"),
    ("products", "Productos"),
    ("price_lists", "Listas de precios"),
    ("sales", "Ventas"),
]

#: The action filter is ``AuditLog.Action.choices`` unchanged plus the one
#: neutral option; the enum is the authoritative catalog of the 23 real
#: actions and their Spanish labels (models.py).
AUDIT_ACTION_CHOICES: list[tuple[str, str]] = [
    ("", "Todas"),
    *AuditLog.Action.choices,
]


class ActorChoiceField(
    forms.ModelChoiceField  # type: ignore[type-arg]
):
    """Actor select labelling every option with the full name.

    The query string carries the UUID (``user=<pk>``), the option shows the
    person, and email stays a search term rather than the visible label - the
    same "full name, email as fallback" rule the affected-record column uses.

    ``ModelChoiceField`` is generic in django-stubs but not subscriptable at
    runtime in Django 6.1, so the ``type-arg`` diagnostic cannot be satisfied
    with real syntax without a TypeError; the ignore is required.
    """

    def label_from_instance(self, obj: User) -> str:
        """Return the actor's full name, falling back to the email."""
        return obj.get_full_name().strip() or obj.email


class AuditFilterForm(forms.Form):
    """Filters for the "Auditoría" screen.

    Optional date bounds over ``AuditLog.created_at``, an actor (UUID), a
    module surface, a real action, an independent "has field values" toggle
    and a text search on record identifier/actor/action-field vocabulary.
    Empty fields mean "no filter", so every dimension stays optional and
    combines freely.

    The two date pickers are capped at today, and the end field's floor
    follows the start live - the same pair of picker rules the sales filters
    use. This is a UX layer only; ``clean`` is the server-side half of the
    rules, and a crafted request still meets it.
    """

    date_from = forms.DateField(
        required=False,
        label="Desde",
        widget=forms.DateInput(
            attrs={
                "type": "date",
                "class": "mt-1 block w-full rounded border border-gray-300 "
                "px-3 py-2 text-sm",
            }
        ),
    )
    date_to = forms.DateField(
        required=False,
        label="Hasta",
        widget=forms.DateInput(
            attrs={
                "type": "date",
                "class": "mt-1 block w-full rounded border border-gray-300 "
                "px-3 py-2 text-sm",
            }
        ),
    )
    user = ActorChoiceField(
        queryset=User.objects.all().order_by("first_name", "last_name", "email"),
        required=False,
        label="Usuario",
        empty_label="Todos",
        widget=forms.Select(
            attrs={
                "class": "mt-1 block w-full rounded border border-gray-300 "
                "px-3 py-2 text-sm",
            }
        ),
    )
    module = forms.ChoiceField(
        required=False,
        label="Módulo",
        choices=AUDIT_MODULE_CHOICES,
        widget=forms.Select(
            attrs={
                "class": "mt-1 block w-full rounded border border-gray-300 "
                "px-3 py-2 text-sm",
            }
        ),
    )
    action = forms.ChoiceField(
        required=False,
        label="Evento",
        choices=AUDIT_ACTION_CHOICES,
        widget=forms.Select(
            attrs={
                "class": "mt-1 block w-full rounded border border-gray-300 "
                "px-3 py-2 text-sm",
            }
        ),
    )
    values = forms.BooleanField(
        required=False,
        label="Solo eventos con cambio de valores",
        widget=forms.CheckboxInput(
            attrs={
                "value": "1",
                "class": "h-4 w-4 rounded border-gray-300 text-blue-600 "
                "focus:ring-blue-500",
            }
        ),
    )
    q = forms.CharField(
        required=False,
        label="Buscar",
        max_length=100,
        widget=forms.TextInput(
            attrs={
                "class": "mt-1 block w-full rounded border border-gray-300 "
                "px-3 py-2 text-sm",
                "placeholder": "Por ID del registro, usuario o acción…",
            }
        ),
    )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Cap both pickers at today and bind the end's floor to the start.

        ``max`` is a day ceiling for the range, not a fixed string, so it is
        computed per instance rather than frozen in the widget declaration.
        The ``:min`` binding names the template's Alpine scope, which is the
        only place these widgets are rendered - the same contract the sales
        list's widgets already rely on.
        """
        super().__init__(*args, **kwargs)
        today = timezone.localdate().isoformat()
        for name in ("date_from", "date_to"):
            self.fields[name].widget.attrs["max"] = today
        self.fields["date_to"].widget.attrs[":min"] = "dateFrom"

    def clean(self) -> dict[str, Any]:
        """Reject a date after today and a range that runs backwards.

        Each complaint is attached to the field the user has to fix, which is
        what keeps "the error shows next to the field" true for the inline
        rendering. The checks are keyed on presence, not on ``required``: an
        open-ended range is a legitimate *query* here ("everything up to
        today" is how the default month itself works).
        """
        cleaned = super().clean() or {}
        today = timezone.localdate()
        date_from = cleaned.get("date_from")
        date_to = cleaned.get("date_to")
        if date_from and date_from > today:
            self.add_error("date_from", FUTURE_DATE_ERROR)
        if date_to and date_to > today:
            self.add_error("date_to", FUTURE_DATE_ERROR)
        if date_from and date_to and date_from > date_to:
            self.add_error("date_from", INVERTED_RANGE_ERROR)
        return cleaned
