"""Business logic for the customers domain.

Services in this module handle client lifecycle operations such as
creation, deactivation, and price list assignment. They enforce the
business rules defined in docs/PRD.md Section 8 (including BR-017: an
optional NIT must carry a valid verification digit and an optional phone
must be a valid Colombian number, both normalized before persisting, and
BR-018: the optional department/municipality pair must match the DIVIPOLA
catalog, likewise persisted in its own spelling) and emit the audit trail
for every sensitive operation: CLIENT_CREATED, CLIENT_UPDATED,
CLIENT_DEACTIVATED, CLIENT_ACTIVATED, and CLIENT_PRICELIST_CHANGED
(``docs/spec-mvp.md`` user story 69). Each audited write happens in the
same transaction as its AuditLog row.
"""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import transaction

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.audit.services import log_action
from apps.customers.exceptions import (
    MUNICIPALITY_WITHOUT_DEPARTMENT_MESSAGE,
    ClientNameRequiredError,
    DefaultPriceListNotFoundError,
    InactivePriceListError,
    InvalidLocationError,
    InvalidNitError,
    InvalidPhoneError,
)
from apps.customers.models import Client
from apps.customers.territories import (
    canonical_department,
    canonical_municipality,
)
from apps.customers.validators import (
    normalize_nit,
    normalize_phone,
    validate_nit,
    validate_phone,
)
from apps.pricing.models import PriceList

CLIENT_ENTITY_TYPE = "customers.client"


def _normalized_contact_fields(nit: str, phone: str) -> tuple[str, str]:
    """Normalize the optional NIT and phone, or raise the matching domain error.

    ``create_client``/``update_client`` enforce BR-017: a NIT must carry a
    valid verification digit and a phone must be a valid Colombian number.
    The validators raise ``ValidationError`` (shared with the forms); here
    each failure is translated to the corresponding domain exception so
    callers that skip the form layer (e.g. Django Admin) get the same typed
    rejection message, attached to the right field.

    Args:
        nit: The raw NIT string (optional).
        phone: The raw phone string (optional).

    Returns:
        A ``(nit, phone)`` pair normalized to bare digits and E.164.

    Raises:
        InvalidNitError: If the NIT fails its verification-digit check.
        InvalidPhoneError: If the phone is not a valid Colombian number.
    """
    try:
        validate_nit(nit)
    except ValidationError as exc:
        raise InvalidNitError() from exc
    try:
        validate_phone(phone)
    except ValidationError as exc:
        raise InvalidPhoneError() from exc
    return normalize_nit(nit), normalize_phone(phone)


def _resolved_location(department: str, municipality: str) -> tuple[str, str]:
    """Resolve a department/municipality pair against the DIVIPOLA catalog.

    Enforces BR-018. Both fields are optional, but not independent:

    - both blank is a Client with no known location, which is allowed;
    - a department alone must still exist in the catalog;
    - a municipality alone is meaningless, because the same name belongs to
      up to four different departments, so it is rejected;
    - both present must exist, and the municipality must belong to that
      department.

    The pair comes back in the catalog's own spelling, which is what gets
    persisted, so a Client's row always matches the catalog instead of
    carrying whatever casing or accents the Administrator typed.

    Args:
        department: The department as typed (may be blank).
        municipality: The municipality as typed (may be blank).

    Returns:
        The ``(department, municipality)`` pair with each value in its
        canonical catalog spelling, both ``""`` when the pair was blank.

    Raises:
        InvalidLocationError: If the pair is not a valid combination in the
            catalog. The exception's ``field`` names the input the
            Administrator has to fix.
    """
    department_name = department.strip()
    municipality_name = municipality.strip()

    if not municipality_name:
        if not department_name:
            return "", ""
        canonical = canonical_department(department_name)
        if canonical is None:
            raise InvalidLocationError(
                f"El departamento '{department_name}' no existe en el "
                f"catálogo DIVIPOLA.",
                field="department",
            )
        return canonical, ""

    if not department_name:
        raise InvalidLocationError(
            MUNICIPALITY_WITHOUT_DEPARTMENT_MESSAGE, field="municipality"
        )

    canonical_department_name = canonical_department(department_name)
    if canonical_department_name is None:
        raise InvalidLocationError(
            f"El departamento '{department_name}' no existe en el catálogo DIVIPOLA.",
            field="department",
        )
    canonical_municipality_name = canonical_municipality(
        canonical_department_name, municipality_name
    )
    if canonical_municipality_name is None:
        raise InvalidLocationError(
            f"El municipio '{municipality_name}' no pertenece al departamento "
            f"'{canonical_department_name}'.",
            field="municipality",
        )
    return canonical_department_name, canonical_municipality_name


def get_default_pricelist() -> PriceList | None:
    """Get the default (fallback) PriceList.

    The bootstrap migration ensures exactly one default exists. This
    function is the single accessor so callers don't need to repeat the
    query logic.

    Returns:
        The default PriceList instance, or None if no default exists.
    """
    return PriceList.objects.filter(is_default=True).first()


def create_client(
    *,
    business_name: str,
    first_name: str,
    first_last_name: str,
    second_name: str = "",
    second_last_name: str = "",
    code: str = "",
    phone: str = "",
    address: str = "",
    municipality: str = "",
    department: str = "",
    contact_info: str = "",
    nit: str = "",
    price_list: PriceList | None = None,
    actor: User | None = None,
) -> Client:
    """Create and persist a new active Client.

    If no PriceList is provided, the default PriceList is assigned
    automatically (FR-027 / spec-mvp US 23). The business_name, first_name,
    and first_last_name are required and must not be blank after stripping
    whitespace.

    Args:
        business_name: Commercial name of the establishment (required).
        first_name: First name of the owner/contact person (required).
        first_last_name: First last name of the owner/contact person (required).
        second_name: Second name of the owner/contact person (optional).
        second_last_name: Second last name of the owner/contact person (optional).
        code: Optional free-form client code.
        phone: Optional phone number; must be a valid Colombian number and
            is persisted normalized to E.164 (BR-017).
        address: Optional physical address.
        municipality: Optional municipality; see ``department`` for the
            BR-018 rules that apply to the pair.
        department: Optional department. Both are optional, but a municipality
            requires a department, and the pair must exist in the DIVIPOLA
            catalog. Both are persisted in the catalog's own spelling
            (BR-018).
        contact_info: Optional additional contact information.
        nit: Optional NIT (tax ID); must carry a valid verification digit
            and is persisted normalized to bare digits (BR-017).
        price_list: Optional PriceList to assign. If not provided, the
            default PriceList is used.
        actor: The User performing the creation (audit).

    Returns:
        The newly created, already-persisted Client.

    Raises:
        ClientNameRequiredError: If any required name field is blank after
            stripping surrounding whitespace.
        DefaultPriceListNotFoundError: If no default PriceList exists and
            none was provided.
        InvalidNitError: If the provided NIT fails the verification-digit
            check (BR-017).
        InvalidPhoneError: If the provided phone is not a valid Colombian
            number (BR-017).
        InvalidLocationError: If the department/municipality pair is not
            valid in the DIVIPOLA catalog (BR-018).
    """
    stripped_business_name = business_name.strip()
    stripped_first_name = first_name.strip()
    stripped_first_last_name = first_last_name.strip()
    if (
        not stripped_business_name
        or not stripped_first_name
        or not stripped_first_last_name
    ):
        raise ClientNameRequiredError()

    if price_list is None:
        price_list = get_default_pricelist()
        if price_list is None:
            raise DefaultPriceListNotFoundError()

    normalized_nit, normalized_phone = _normalized_contact_fields(nit, phone)
    resolved_department, resolved_municipality = _resolved_location(
        department, municipality
    )

    client = Client(
        business_name=stripped_business_name,
        first_name=stripped_first_name,
        second_name=second_name.strip(),
        first_last_name=stripped_first_last_name,
        second_last_name=second_last_name.strip(),
        code=code.strip(),
        phone=normalized_phone,
        address=address.strip(),
        municipality=resolved_municipality,
        department=resolved_department,
        contact_info=contact_info.strip(),
        nit=normalized_nit,
        is_active=True,
        price_list=price_list,
    )
    with transaction.atomic():
        client.save()
        log_action(
            user=actor,
            action=AuditLog.Action.CLIENT_CREATED,
            entity_type=CLIENT_ENTITY_TYPE,
            entity_id=client.pk,
        )
    return client


def deactivate_client(client: Client, *, actor: User | None = None) -> Client:
    """Soft-deactivate a Client so it cannot have new sales registered.

    Deactivation never touches historical Sale data (BR-009). The
    operation is logically idempotent: deactivating an already-inactive
    Client returns immediately without issuing another UPDATE or firing
    post_save signals, so repeated calls are no-ops (and, on the audit
    side, emit no CLIENT_DEACTIVATED record).

    Args:
        client: The Client instance to deactivate.
        actor: The User performing the deactivation (audit).

    Returns:
        The deactivated Client (persisted as is_active=False).
    """
    if not client.is_active:
        return client
    with transaction.atomic():
        client.is_active = False
        client.save(update_fields=["is_active"])
        log_action(
            user=actor,
            action=AuditLog.Action.CLIENT_DEACTIVATED,
            entity_type=CLIENT_ENTITY_TYPE,
            entity_id=client.pk,
            field="is_active",
            old_value=True,
            new_value=False,
        )
    return client


def activate_client(client: Client, *, actor: User | None = None) -> Client:
    """Re-activate a previously deactivated Client.

    Deactivation is reversible, so this returns a Client to an active
    state so it can receive new sales again. The operation is logically
    idempotent: activating an already-active Client returns immediately
    without issuing another UPDATE or firing post_save signals (and, on the
    audit side, emits no CLIENT_ACTIVATED record).

    Args:
        client: The Client instance to activate.
        actor: The User performing the reactivation (audit).

    Returns:
        The activated Client (persisted as is_active=True).
    """
    if client.is_active:
        return client
    with transaction.atomic():
        client.is_active = True
        client.save(update_fields=["is_active"])
        log_action(
            user=actor,
            action=AuditLog.Action.CLIENT_ACTIVATED,
            entity_type=CLIENT_ENTITY_TYPE,
            entity_id=client.pk,
            field="is_active",
            old_value=False,
            new_value=True,
        )
    return client


def update_client(
    client: Client,
    *,
    business_name: str,
    first_name: str,
    first_last_name: str,
    second_name: str = "",
    second_last_name: str = "",
    code: str = "",
    phone: str = "",
    address: str = "",
    municipality: str = "",
    department: str = "",
    contact_info: str = "",
    nit: str = "",
    actor: User | None = None,
) -> Client:
    """Update a Client's display fields through the service.

    Editing a Client enforces the same rules as creation: the non-blank name
    invariant, the optional-but-valid NIT/phone (BR-017) and the optional
    department/municipality pair (BR-018). This function is the service seam
    for admin writes so audit wiring lives here, not in the admin: each field
    that actually changed is recorded as a separate CLIENT_UPDATED row.

    The price_list is intentionally not changed here; price list
    reassignment is a separate operation if needed.

    Args:
        client: The Client instance to update (already persisted).
        business_name: The new commercial name.
        first_name: The new first name.
        first_last_name: The new first last name.
        second_name: The new second name.
        second_last_name: The new second last name.
        code: The new free-form code.
        phone: The new phone number; must be a valid Colombian number and
            is persisted normalized to E.164 (BR-017).
        address: The new address.
        municipality: The new municipality; see ``department`` for the
            BR-018 rules that apply to the pair.
        department: The new department. Both are optional, but a municipality
            requires a department, and the pair must exist in the DIVIPOLA
            catalog. Both are persisted in the catalog's own spelling
            (BR-018).
        contact_info: The new contact info.
        nit: The new NIT; must carry a valid verification digit and is
            persisted normalized to bare digits (BR-017).
        actor: The User performing the update (audit).

    Returns:
        The updated, already-persisted Client.

    Raises:
        ClientNameRequiredError: If any required name field is blank after
            stripping surrounding whitespace.
        InvalidNitError: If the provided NIT fails the verification-digit
            check (BR-017).
        InvalidPhoneError: If the provided phone is not a valid Colombian
            number (BR-017).
        InvalidLocationError: If the department/municipality pair is not
            valid in the DIVIPOLA catalog (BR-018).
    """
    stripped_business_name = business_name.strip()
    stripped_first_name = first_name.strip()
    stripped_first_last_name = first_last_name.strip()
    if (
        not stripped_business_name
        or not stripped_first_name
        or not stripped_first_last_name
    ):
        raise ClientNameRequiredError()

    normalized_nit, normalized_phone = _normalized_contact_fields(nit, phone)
    resolved_department, resolved_municipality = _resolved_location(
        department, municipality
    )

    updated_fields = [
        "business_name",
        "first_name",
        "second_name",
        "first_last_name",
        "second_last_name",
        "code",
        "phone",
        "address",
        "municipality",
        "department",
        "contact_info",
        "nit",
    ]
    new_values = {
        "business_name": stripped_business_name,
        "first_name": stripped_first_name,
        "second_name": second_name.strip(),
        "first_last_name": stripped_first_last_name,
        "second_last_name": second_last_name.strip(),
        "code": code.strip(),
        "phone": normalized_phone,
        "address": address.strip(),
        "municipality": resolved_municipality,
        "department": resolved_department,
        "contact_info": contact_info.strip(),
        "nit": normalized_nit,
    }
    changed_fields = [
        field for field in updated_fields if getattr(client, field) != new_values[field]
    ]
    old_values = {field: getattr(client, field) for field in changed_fields}
    for field in updated_fields:
        setattr(client, field, new_values[field])

    with transaction.atomic():
        if changed_fields:
            client.save(update_fields=changed_fields)
            for field in changed_fields:
                log_action(
                    user=actor,
                    action=AuditLog.Action.CLIENT_UPDATED,
                    entity_type=CLIENT_ENTITY_TYPE,
                    entity_id=client.pk,
                    field=field,
                    old_value=old_values[field],
                    new_value=new_values[field],
                )
    return client


def assign_client_pricelist(
    client: Client,
    price_list: PriceList,
    *,
    actor: User | None = None,
) -> Client:
    """Reassign a Client to a different PriceList.

    This is an explicit commercial operation. The default PriceList is a
    valid target. Reassigning an inactive Client is allowed. The operation
    is idempotent if the Client already has the target PriceList (and then
    emits no CLIENT_PRICELIST_CHANGED record).

    The active-target check and the write run under ``SELECT ... FOR UPDATE``
    on the target PriceList row, the same lock ``deactivate_pricelist`` takes.
    Without it, a concurrent deactivation that counts zero Clients could
    commit ``is_active = False`` right after this check passed, leaving a
    Client assigned to an inactive list. Holding the row lock serializes the
    two operations: whichever commits first determines the outcome (the
    deactivation sees the reassigned Client and is blocked, or this raises
    ``InactivePriceListError`` after commit).

    Args:
        client: The Client to reassign (active or inactive).
        price_list: The target PriceList (must be active).
        actor: The User performing the reassignment (audit).

    Returns:
        The Client with the updated PriceList (persisted).

    Raises:
        InactivePriceListError: If the target PriceList is inactive.
    """
    with transaction.atomic():
        locked: PriceList = PriceList.objects.select_for_update().get(pk=price_list.pk)
        if not locked.is_active:
            raise InactivePriceListError(price_list.name)
        if client.price_list == price_list:
            return client
        previous_list = client.price_list
        client.price_list = price_list
        client.save(update_fields=["price_list"])
        log_action(
            user=actor,
            action=AuditLog.Action.CLIENT_PRICELIST_CHANGED,
            entity_type=CLIENT_ENTITY_TYPE,
            entity_id=client.pk,
            field="price_list",
            old_value=previous_list,
            new_value=price_list,
        )
    return client
