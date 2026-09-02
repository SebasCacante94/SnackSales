"""Forms for the sales domain.

Presentation-layer forms that validate input shape only. Business rules
are enforced in services.py.
"""

from django import forms

from apps.accounts.models import User
from apps.customers.models import Client
from apps.sales.models import Sale


class SalesFilterForm(forms.Form):
    """Filter form for the Administrator's sales list.

    Validates input shape (date format, valid UUIDs) but does not enforce
    business rules. Empty fields are treated as "no filter" and skipped
    in the view queryset.
    """

    date_from = forms.DateField(
        required=False,
        label="Fecha desde",
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    date_to = forms.DateField(
        required=False,
        label="Fecha hasta",
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    client = forms.ModelChoiceField(
        queryset=Client.objects.filter(is_active=True).order_by("business_name"),
        required=False,
        label="Cliente",
        empty_label="Todos",
    )
    vendor = forms.ModelChoiceField(
        queryset=User.objects.filter(is_active=True).order_by(
            "first_name", "last_name"
        ),
        required=False,
        label="Vendedor",
        empty_label="Todos",
    )
    status = forms.ChoiceField(
        required=False,
        label="Estado",
        choices=[("", "Todos"), *list(Sale.Status.choices)],
    )
