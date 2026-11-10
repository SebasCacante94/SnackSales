"""Forms for the customers domain.

Presentation-layer forms that validate input shape only. Business rules
(the three required names, the default PriceList guarantee) are enforced
in ``services.py`` - a form never decides whether a Client may be created.
"""

from __future__ import annotations

from django import forms

from apps.customers.validators import validate_nit, validate_phone
from apps.pricing.models import PriceList

_INPUT_CLASS = "w-full rounded border border-gray-300 px-3 py-2 text-sm"
_SELECT_CLASS = f"{_INPUT_CLASS} cursor-pointer"

_REQUIRED_NAME_FIELDS = ("business_name", "first_name", "first_last_name")


class ClientCreateForm(forms.Form):
    """Form for the Administrator "Nuevo cliente" screen.

    Exposes every Client display field an Administrator may type. The three
    owner/business names are left optional in shape on purpose: the
    "names must not be blank" rule lives only in ``create_client`` (raised
    as ``ClientNameRequiredError``), so the view can attach the service's
    exact message inline instead of duplicating the business rule here.
    ``price_list`` is also optional in shape - the service auto-assigns the
    default list when none is submitted, keeping the default-list guarantee
    with the service.

    ``required_name_fields`` is the single presentation-side record of which
    fields the domain requires; the view and template read it from the form,
    never restating the field names themselves.
    """

    required_name_fields = _REQUIRED_NAME_FIELDS

    def blank_name_fields(self) -> tuple[str, ...]:
        """Return the required name fields that were submitted blank.

        This does not enforce the rule - ``create_client`` is the source of
        truth for whether creation is rejected. It only tells the view which
        of the form's fields were blank so the service's
        ``ClientNameRequiredError`` message can be attached exactly where the
        user must fix it.
        """
        return tuple(
            name
            for name in self.required_name_fields
            if not self.cleaned_data.get(name)
        )

    business_name = forms.CharField(
        label="Nombre comercial",
        max_length=200,
        strip=True,
        required=False,
        widget=forms.TextInput(
            attrs={
                "class": _INPUT_CLASS,
                "placeholder": "Nombre del establecimiento",
                "autocomplete": "organization",
            }
        ),
    )
    first_name = forms.CharField(
        label="Primer nombre",
        max_length=100,
        strip=True,
        required=False,
        widget=forms.TextInput(
            attrs={
                "class": _INPUT_CLASS,
                "placeholder": "Primer nombre del dueño o contacto",
                "autocomplete": "given-name",
            }
        ),
    )
    second_name = forms.CharField(
        label="Segundo nombre",
        max_length=100,
        strip=True,
        required=False,
        widget=forms.TextInput(
            attrs={
                "class": _INPUT_CLASS,
                "placeholder": "Segundo nombre (opcional)",
                "autocomplete": "additional-name",
            }
        ),
    )
    first_last_name = forms.CharField(
        label="Primer apellido",
        max_length=100,
        strip=True,
        required=False,
        widget=forms.TextInput(
            attrs={
                "class": _INPUT_CLASS,
                "placeholder": "Primer apellido del dueño o contacto",
                "autocomplete": "family-name",
            }
        ),
    )
    second_last_name = forms.CharField(
        label="Segundo apellido",
        max_length=100,
        strip=True,
        required=False,
        widget=forms.TextInput(
            attrs={
                "class": _INPUT_CLASS,
                "placeholder": "Segundo apellido (opcional)",
            }
        ),
    )
    code = forms.CharField(
        label="Código",
        max_length=50,
        strip=True,
        required=False,
        widget=forms.TextInput(
            attrs={
                "class": _INPUT_CLASS,
                "placeholder": "Código interno (opcional)",
            }
        ),
    )
    phone = forms.CharField(
        label="Teléfono",
        max_length=30,
        strip=True,
        required=False,
        validators=[validate_phone],
        widget=forms.TextInput(
            attrs={
                "class": _INPUT_CLASS,
                "placeholder": "Número de teléfono",
                "autocomplete": "tel",
            }
        ),
    )
    address = forms.CharField(
        label="Dirección",
        strip=True,
        required=False,
        widget=forms.Textarea(
            attrs={
                "class": _INPUT_CLASS,
                "rows": "2",
                "placeholder": "Dirección o puntos de referencia",
            }
        ),
    )
    department = forms.CharField(
        label="Departamento",
        max_length=100,
        strip=True,
        required=False,
        widget=forms.TextInput(
            attrs={"class": _INPUT_CLASS, "placeholder": "Departamento (opcional)"}
        ),
    )
    municipality = forms.CharField(
        label="Municipio",
        max_length=100,
        strip=True,
        required=False,
        widget=forms.TextInput(
            attrs={"class": _INPUT_CLASS, "placeholder": "Municipio (opcional)"}
        ),
    )
    contact_info = forms.CharField(
        label="Información de contacto",
        strip=True,
        required=False,
        widget=forms.Textarea(
            attrs={
                "class": _INPUT_CLASS,
                "rows": "2",
                "placeholder": "Información adicional de contacto",
            }
        ),
    )
    nit = forms.CharField(
        label="NIT",
        max_length=30,
        strip=True,
        required=False,
        validators=[validate_nit],
        widget=forms.TextInput(
            attrs={
                "class": _INPUT_CLASS,
                "placeholder": "NIT (opcional)",
                "autocomplete": "off",
            }
        ),
    )
    price_list = forms.ModelChoiceField(
        label="Lista de precios",
        queryset=PriceList.objects.filter(is_active=True).order_by("name"),
        required=False,
        empty_label=None,
        widget=forms.Select(attrs={"class": _SELECT_CLASS}),
    )


class ClientUpdateForm(ClientCreateForm):
    """Form for the Administrator "Editar cliente" screen.

    Reuses the create form's field set unchanged - every Client display
    field is editable and ``is_active`` is never a field here, so a tampered
    POST with an ``is_active``/``status`` parameter is ignored by the form
    and can never change the Client's state (state changes belong to the
    status toggle). The two differences from ``ClientCreateForm`` are
    deliberate:

    - ``price_list`` accepts **any** PriceList, active or inactive. The
      active-target rule is a domain rule enforced by
      ``assign_client_pricelist`` (it raises ``InactivePriceListError``), so
      the form must let an inactive selection through to the service instead
      of rejecting it at shape-validation with a generic "select a valid
      choice" message. This also lets the rejected selection stay selected
      when the page re-renders with the domain error inline.
    - ``price_list`` is required, because every persisted Client always has
      exactly one PriceList; a missing value is a malformed request.

    The three required names stay optional in shape and are enforced by the
    service (``ClientNameRequiredError``), exactly as on create.
    """

    price_list = forms.ModelChoiceField(
        label="Lista de precios",
        queryset=PriceList.objects.all().order_by("name"),
        required=True,
        empty_label=None,
        widget=forms.Select(attrs={"class": _SELECT_CLASS}),
    )
