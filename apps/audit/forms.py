"""Forms for the read-only "Auditoría" query screen (ADR 0012).

Presentation-layer form that validates the shape of a query, never a write:
the two date rules the screen may not cross - a date after today, and a
range that runs backwards - are validated here once, as properties of the
query the form represents. The immutable ``AuditLog`` (ADR 0002) has no
model form because no screen ever edits a row. The other audit dimensions
(actor, module, action, values, text search) arrive in their own tickets.

The current-month default is deliberately not enforced here: the view
decides what a bare URL means (its default-range state) and binds this form
with those dates, so the form only ever validates what was *submitted*.
"""

from __future__ import annotations

from typing import Any

from django import forms
from django.utils import timezone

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


class AuditFilterForm(forms.Form):
    """Date-range filter for the "Auditoría" screen.

    Optional ``date_from``/``date_to`` bounds over ``AuditLog.created_at``.
    Empty fields mean "no bound", so an open-ended range is a legitimate
    query. Both pickers are capped at today, and the end field's lower bound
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
