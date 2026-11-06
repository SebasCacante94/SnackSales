"""The date-range rules every filtered list and export shares.

The sales list, the sales export, the audit list and the inventory ledger all
offer a date range, and a user moving between them must meet one rule and one
wording. Keeping the two error sentences and the three comparisons here means
a change is made once: the forms still own their fields and attach the
complaint to the field the user has to fix, but the judgement is this module's.

The day boundaries those ranges compare against live in
:mod:`core.local_day`, which services may import without pulling form
machinery into their dependency graph.

The rules are deliberately only about shape: a bound after today is impossible
(a Sale, an audit event or a stock movement cannot exist in the future) and a
range that runs backwards describes nothing. Empty bounds stay legitimate, so
an open-ended range is still a valid query; the default current-month window
is each view's decision, not this helper's.
"""

from __future__ import annotations

from datetime import date

from django import forms
from django.utils import timezone

#: One wording for a reversed range, shared verbatim by every screen that
#: offers one. The templates repeat the sentence because a template cannot
#: import a constant; the tests pin that every surface renders this string.
INVERTED_RANGE_ERROR = "La fecha inicial no puede ser posterior a la fecha final."

#: One wording for a date past today, shared for the same reason. The picker's
#: ``max`` bound is the front of this rule; this helper is what a crafted
#: request that ignored the bound still meets.
FUTURE_DATE_ERROR = "La fecha no puede ser posterior a hoy."


def add_date_range_errors(
    form: forms.Form, *, date_from: date | None, date_to: date | None
) -> None:
    """Attach the shared date-range complaints to ``form``'s own fields.

    Args:
        form: The bound form receiving the errors. Its fields must be named
            ``date_from`` and ``date_to``; every surface in this codebase uses
            those names.
        date_from: The inclusive lower bound, or None for an open range.
        date_to: The inclusive upper bound, or None for an open range.

    The complaints are attached to the field the user has to fix, which is
    what keeps "the error shows next to the field" true on every screen. The
    checks are keyed on presence, not on ``required``: an open-ended range is a
    legitimate query. A future date is reported on its own bound; an inverted
    range is reported on the start, because that is the value to move.
    """
    today = timezone.localdate()
    if date_from and date_from > today:
        form.add_error("date_from", FUTURE_DATE_ERROR)
    if date_to and date_to > today:
        form.add_error("date_to", FUTURE_DATE_ERROR)
    if date_from and date_to and date_from > date_to:
        form.add_error("date_from", INVERTED_RANGE_ERROR)
