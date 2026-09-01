"""Business logic for the customers domain.

Services in this module handle client lifecycle operations such as
creation, deactivation, and price list assignment. They enforce the
business rules defined in docs/PRD.md Section 8.

Audit integration (CLIENT_CREATED, CLIENT_UPDATED, CLIENT_DEACTIVATED)
is a deliberate later ticket (11). The event catalog already defines
these values on AuditLog.Action but emitting records from this module
is not wired yet.
"""

from __future__ import annotations

from django.db import transaction

from apps.customers.exceptions import (
    ClientNameRequiredError,
    DefaultPriceListNotFoundError,
    InactivePriceListError,
)
from apps.customers.models import Client
from apps.pricing.models import PriceList


def get_default_pricelist() -> PriceList:
    """Get the default (fallback) PriceList.

    The bootstrap migration ensures exactly one default exists. This
    function is the single accessor so callers don't need to repeat the
    query logic.

    Returns:
        The default PriceList instance.

    Raises:
        DefaultPriceListNotFoundError: If no default exists.
    """
    price_list = PriceList.objects.filter(is_default=True).first()
    if price_list is None:
        raise DefaultPriceListNotFoundError()
    return price_list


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
        phone: Optional phone number.
        address: Optional physical address.
        municipality: Optional municipality.
        department: Optional department.
        contact_info: Optional additional contact information.
        nit: Optional NIT (tax ID).
        price_list: Optional PriceList to assign. If not provided, the
            default PriceList is used.

    Returns:
        The newly created, already-persisted Client.

    Raises:
        ClientNameRequiredError: If any required name field is blank after
            stripping surrounding whitespace.
        DefaultPriceListNotFoundError: If no default PriceList exists and
            none was provided.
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

    client = Client(
        business_name=stripped_business_name,
        first_name=stripped_first_name,
        second_name=second_name.strip(),
        first_last_name=stripped_first_last_name,
        second_last_name=second_last_name.strip(),
        code=code.strip(),
        phone=phone.strip(),
        address=address.strip(),
        municipality=municipality.strip(),
        department=department.strip(),
        contact_info=contact_info.strip(),
        nit=nit.strip(),
        is_active=True,
        price_list=price_list,
    )
    client.save()
    return client


def deactivate_client(client: Client) -> Client:
    """Soft-deactivate a Client so it cannot have new sales registered.

    Deactivation never touches historical Sale data (BR-009). The
    operation is logically idempotent: deactivating an already-inactive
    Client returns immediately without issuing another UPDATE or firing
    post_save signals, so repeated calls are no-ops.

    Args:
        client: The Client instance to deactivate.

    Returns:
        The deactivated Client (persisted as is_active=False).
    """
    if not client.is_active:
        return client
    client.is_active = False
    client.save(update_fields=["is_active"])
    return client


def activate_client(client: Client) -> Client:
    """Re-activate a previously deactivated Client.

    Deactivation is reversible, so this returns a Client to an active
    state so it can receive new sales again. The operation is logically
    idempotent: activating an already-active Client returns immediately
    without issuing another UPDATE or firing post_save signals.

    Args:
        client: The Client instance to activate.

    Returns:
        The activated Client (persisted as is_active=True).
    """
    if client.is_active:
        return client
    client.is_active = True
    client.save(update_fields=["is_active"])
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
) -> Client:
    """Update a Client's display fields through the service.

    Editing a Client has no business rules beyond the non-blank name
    invariant shared with creation. This function is the service seam for
    admin writes so future audit wiring lives here, not in the admin.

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
        phone: The new phone number.
        address: The new address.
        municipality: The new municipality.
        department: The new department.
        contact_info: The new contact info.
        nit: The new NIT.

    Returns:
        The updated, already-persisted Client.

    Raises:
        ClientNameRequiredError: If any required name field is blank after
            stripping surrounding whitespace.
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

    client.business_name = stripped_business_name
    client.first_name = stripped_first_name
    client.second_name = second_name.strip()
    client.first_last_name = stripped_first_last_name
    client.second_last_name = second_last_name.strip()
    client.code = code.strip()
    client.phone = phone.strip()
    client.address = address.strip()
    client.municipality = municipality.strip()
    client.department = department.strip()
    client.contact_info = contact_info.strip()
    client.nit = nit.strip()
    client.save(
        update_fields=[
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
    )
    return client


def assign_client_pricelist(client: Client, price_list: PriceList) -> Client:
    """Reassign a Client to a different PriceList.

    This is an explicit commercial operation. The default PriceList is a
    valid target. Reassigning an inactive Client is allowed. The operation
    is idempotent if the Client already has the target PriceList.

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
        client.price_list = price_list
        client.save(update_fields=["price_list"])
    return client
