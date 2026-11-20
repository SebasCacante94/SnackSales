"""Domain exceptions for the inventory domain."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import UUID

from core.exceptions import SnackSalesError

if TYPE_CHECKING:
    from apps.inventory.models import ConsistencyVerdict


@dataclass(frozen=True)
class StockShortfall:
    """One Product's shortfall inside a rejected sale confirmation.

    Carries the numbers the confirmation was judged against so a future
    interface can name exactly what was missing instead of reporting a
    bare failure (ADR 0016). ``shortfall`` is ``requested - available``,
    the units the Sale wanted but the shelf did not have.

    Attributes:
        product_name: Name of the deficient Product.
        requested: Units the Sale asked for.
        available: Units actually in stock at confirmation time.
        shortfall: ``requested - available``, always positive here.
    """

    product_name: str
    requested: int
    available: int
    shortfall: int


class InventoryPermissionDeniedError(SnackSalesError):
    """Raised when a manual inventory operation lacks its catalog permission.

    Every manual stock write is gated in the service layer - not by hiding
    anything in a presentation that does not exist yet - on the matching
    ``inventory.*`` catalog codename (ADR 0016, BR-033): an actor who is
    not an Administrator holding the permission is refused here, by direct
    service invocation, exactly as a screen-less caller would reach it.
    A ``None`` actor is never authorized: a manual stock change is a
    human act, always attributable.
    """

    def __init__(self, codename: str) -> None:
        """Initialize with the denied catalog codename for error context.

        Args:
            codename: The inventory codename the actor failed to hold.
        """
        self.codename = codename
        super().__init__(
            "No tienes permiso para realizar operaciones manuales de inventario."
        )


class StockControlAlreadyActiveError(SnackSalesError):
    """Raised when activating stock control that is already active.

    Activation is not idempotent by design: it opens a control generation
    with a physical count, so activating an already-controlled Product
    would silently replace a live balance instead of recounting it. A
    recount belongs to the counting operations; reactivation is only
    reachable after an explicit deactivation.
    """

    def __init__(self, product_name: str) -> None:
        """Initialize with the product name for error context.

        Args:
            product_name: Name of the Product whose control is active.
        """
        self.product_name = product_name
        super().__init__(
            f"El producto '{product_name}' ya tiene el control de existencias "
            "activo. Desactívalo primero para abrir una nueva generación."
        )


class InvalidEntryOriginError(SnackSalesError):
    """Raised when a physical entry carries no origin the service accepts.

    The origin is what makes a ``receipt`` row explainable: an unlabeled
    entry is exactly the number-no-one-can-explain the ledger exists to
    prevent, so a missing, empty or unknown origin is refused loudly
    instead of recorded as an anonymous arrival (FR-039). The two origins
    that exist are ``general`` (a plain arrival) and ``sale_return``
    (merchandise coming back against the Sale it was sold from).
    """

    def __init__(self, origin: object) -> None:
        """Initialize with the rejected origin for error context.

        Args:
            origin: The submitted origin, rendered into the message.
        """
        self.origin = origin
        super().__init__(
            "El origen de la entrada es obligatorio y debe ser 'general' o "
            f"'sale_return'. Se recibió: {origin!r}."
        )


class EntrySaleReferenceRequiredError(SnackSalesError):
    """Raised when a sale-linked entry carries no Sale reference.

    ``register_entry(origin="sale_return")`` exists to record merchandise
    coming back *against the Sale it was sold from* (FR-041 / ADR 0016),
    so the commercial origin is the whole point of the movement: without
    it the ``receipt`` row would be an anonymous arrival claiming a return
    nobody can trace, which is exactly what the ledger is there to
    prevent.
    """

    def __init__(self, product_name: str) -> None:
        """Initialize with the Product for error context.

        Args:
            product_name: Name of the Product the entry targets.
        """
        self.product_name = product_name
        super().__init__(
            f"La entrada de '{product_name}' con origen 'sale_return' debe "
            "indicar la venta de origen de la mercancía."
        )


class EntryNoteRequiredError(SnackSalesError):
    """Raised when a sale-linked entry carries no identifying note.

    The ADR makes the note mandatory on this path alone: a ``receipt`` row
    that keeps the commercial reference must also say in words which
    return it is, so the business can still understand the movement when
    reading the ledger without reconstructing it from foreign keys
    (FR-041). Whitespace alone is not a note.
    """

    def __init__(self, product_name: str, sale_id: UUID) -> None:
        """Initialize with the Product and the Sale the note must identify.

        Args:
            product_name: Name of the Product the entry targets.
            sale_id: Primary key of the Sale the entry references.
        """
        self.product_name = product_name
        self.sale_id = sale_id
        super().__init__(
            f"La entrada de '{product_name}' asociada a la venta {sale_id} debe "
            "llevar una nota que identifique la devolución."
        )


class EntrySaleReferenceNotAllowedError(SnackSalesError):
    """Raised when a plain arrival is given a Sale it may not carry.

    ``general`` is a merchandise arrival with no commercial origin
    (FR-039): accepting a Sale there would either drop the reference the
    caller believes was recorded, or record one the origin does not
    explain. The ``sale`` reference belongs to ``origin="sale_return"``
    alone, so the mismatch is refused rather than silently resolved.
    """

    def __init__(self, origin: object) -> None:
        """Initialize with the origin that carried the reference.

        Args:
            origin: The submitted origin, rendered into the message.
        """
        self.origin = origin
        super().__init__(
            "Una entrada con un origen que no es 'sale_return' no puede llevar "
            "una venta de origen: la referencia comercial corresponde "
            f"exclusivamente a 'sale_return'. Se recibió el origen: {origin!r}."
        )


class EntrySaleNotFoundError(SnackSalesError):
    """Raised when the Sale a sale-linked entry points at does not exist.

    The service resolves the reference before believing it (ADR 0016):
    an instance that was never persisted - or an identifier handed over
    by a future screen - carries a key but no history, and a commercial
    reference to nothing must never become stock.
    """

    def __init__(self, product_name: str, sale_id: UUID) -> None:
        """Initialize with the Product and the unresolvable Sale.

        Args:
            product_name: Name of the Product the entry targets.
            sale_id: Primary key of the Sale that could not be found.
        """
        self.product_name = product_name
        self.sale_id = sale_id
        super().__init__(
            f"La venta {sale_id} no existe: la entrada de '{product_name}' no "
            "puede conservar una referencia comercial a una venta desconocida."
        )


class EntryDeductionNotFoundError(SnackSalesError):
    """Raised when the referenced Sale never deducted the Product.

    The entry path only re-enters merchandise a Sale really took out: the
    historical deduction is what makes the commercial origin true and
    what the prior-generation quota is measured against (ADR 0016). A
    Sale with no lifecycle movement for this Product took none of it, so
    letting merchandise in against it would invent stock from a
    reference that never happened.
    """

    def __init__(self, product_name: str, sale_id: UUID) -> None:
        """Initialize with the Product and the Sale that deducted nothing.

        Args:
            product_name: Name of the Product the entry targets.
            sale_id: Primary key of the Sale without a deduction.
        """
        self.product_name = product_name
        self.sale_id = sale_id
        super().__init__(
            f"La venta {sale_id} nunca descontó el producto '{product_name}': "
            "no hay mercancía de esa venta que pueda volver a entrar."
        )


class EntryCurrentGenerationSaleError(SnackSalesError):
    """Raised when a sale-linked entry targets a Sale with no prior deduction.

    The linked entry door re-enters merchandise a Sale deducted under a
    *closed* control generation (BR-031). A Sale whose net deduction sits
    entirely in the generation in force - or whose prior deduction was
    already fully returned inside those closed generations - has no
    prior-generation units to bring back through it: the current
    generation's units are returned with ``record_sale_return``, which
    consumes the pending. Refusing with this error - distinct from an
    exhausted quota - tells the caller which door the merchandise belongs
    to instead of reporting a misleading "nothing left to re-enter" when
    the current generation is exactly where the deduction lives.
    """

    def __init__(self, product_name: str, sale_id: UUID) -> None:
        """Initialize with the Product and the current-generation Sale.

        Args:
            product_name: Name of the Product the entry targets.
            sale_id: Primary key of the Sale without a prior deduction.
        """
        self.product_name = product_name
        self.sale_id = sale_id
        super().__init__(
            f"La venta {sale_id} no tiene deducciones netas en generaciones "
            f"anteriores del producto '{product_name}': la entrada asociada a "
            "una venta reingresa únicamente mercancía descontada en una "
            "generación cerrada. Las unidades descontadas en la generación "
            "vigente se devuelven con la devolución de venta."
        )


class EntryExceedsReentryQuotaError(SnackSalesError):
    """Raised when a sale-linked entry exceeds what has not come back yet.

    The quota is the Sale's historical deduction minus the entries that
    already re-entered against it (BR-031), so a second entry only ever
    meets what the first one left and double counting is impossible by
    construction. Exceeding it would claim merchandise arrived from a
    Sale that never gave it out - or gave it out once, already returned -
    so the service refuses with the numbers the attempt was judged
    against, leaving no movement, no balance change and no audit row.
    """

    def __init__(self, product_name: str, requested: int, quota: int) -> None:
        """Initialize with the Product and the arithmetic behind the refusal.

        Args:
            product_name: Name of the Product the entry targets.
            requested: Units the entry tried to register.
            quota: Units of that Sale still able to re-enter.
        """
        self.product_name = product_name
        self.requested = requested
        self.quota = quota
        super().__init__(
            f"La entrada de {requested} unidades de '{product_name}' excede la "
            f"cantidad de la venta que todavía puede reingresar ({quota} "
            "unidades). Solo puede entrar la mercancía descontada por esa venta "
            "que aún no ha vuelto al almacén."
        )


class InvalidStockQuantityError(SnackSalesError):
    """Raised when a manual operation is given a quantity it cannot record.

    Quantities are whole units above zero: a fractional one would have to
    be rounded or truncated (never silently), and zero would ask the
    ledger to store a movement a dictated kind refuses (a ``receipt`` or
    a ``loss`` may not be zero). ``bool`` is rejected even though it is an
    ``int`` subclass, matching the sale-quantity rule.
    """

    def __init__(self, quantity: object) -> None:
        """Initialize with the offending quantity for error context.

        Args:
            quantity: The rejected value, rendered into the message.
        """
        self.quantity = quantity
        super().__init__(
            "La cantidad debe ser un número entero de unidades mayor que "
            f"cero. Se recibió: {quantity}."
        )


class InvalidStockDeltaError(SnackSalesError):
    """Raised when a correction carries a delta that is not whole units.

    A correction is a signed adjustment in whole units: the physical sign
    says which way the merchandise moved (positive = entry, negative =
    exit), and zero is legal because confirming a balance that already
    matched is evidence. Anything that is not an ``int`` - a fraction
    that would have to be rounded, a string, a ``bool`` - is refused
    rather than guessed at.
    """

    def __init__(self, delta: object) -> None:
        """Initialize with the offending delta for error context.

        Args:
            delta: The rejected value, rendered into the message.
        """
        self.delta = delta
        super().__init__(
            "El ajuste debe ser un número entero de unidades: positivo "
            f"para entrada y negativo para salida. Se recibió: {delta}."
        )


class InvalidStockCountError(SnackSalesError):
    """Raised when a physical count is not a whole, non-negative number of units.

    A count reflects physical reality in whole units (FR-036): a negative
    count is meaningless and a fractional one would have to be rounded or
    truncated, which must never happen silently. ``bool`` is rejected even
    though it is an ``int`` subclass, matching the sale-quantity rule.
    """

    def __init__(self, count: object) -> None:
        """Initialize with the offending count for error context.

        Args:
            count: The rejected value, rendered into the message.
        """
        super().__init__(
            "El conteo debe ser un número entero de unidades mayor o igual "
            f"a cero. Se recibió: {count}."
        )


class InvalidMinimumLevelError(SnackSalesError):
    """Raised when a minimum is not a whole, non-negative number of units.

    The minimum is configuration the business chooses, not a balance the
    shelf holds (FR-034 / BR-034): a negative one would classify no stock
    at all, and a fractional one would have to be rounded or truncated,
    which must never happen silently. It is deliberately its own error
    instead of ``InvalidStockCountError`` - a count answers "what is
    there", a minimum answers "how low is too low", and a screen refused
    on one of them must not be told about the other. ``bool`` is rejected
    even though it is an ``int`` subclass, matching the sale-quantity rule.
    """

    def __init__(self, min_level: object) -> None:
        """Initialize with the offending minimum for error context.

        Args:
            min_level: The rejected value, rendered into the message.
        """
        self.min_level = min_level
        super().__init__(
            "El mínimo de existencias debe ser un número entero mayor o igual "
            f"a cero. Se recibió: {min_level}."
        )


class StockControlInactiveError(SnackSalesError):
    """Raised when a manual operation targets a Product not under control.

    Deactivation freezes the balance and halts *all* movement writing
    (BR-028), and a Product nobody ever activated has no balance to move.
    Either way the system refuses instead of inventing history for
    merchandise it was not counting, and the caller must activate control
    with a physical count first.
    """

    def __init__(self, product_name: str) -> None:
        """Initialize with the product name for error context.

        Args:
            product_name: Name of the Product whose control is inactive.
        """
        self.product_name = product_name
        super().__init__(
            f"El producto '{product_name}' no tiene el control de existencias "
            "activo. Actívalo con un conteo físico antes de registrar "
            "operaciones manuales."
        )


class StockBalanceWouldGoNegativeError(SnackSalesError):
    """Raised when a manual operation would drive the balance below zero.

    The balance is a physical quantity: there cannot be fewer than zero
    units on the shelf (FR-035), and the database check constraint would
    reject the resulting movement anyway. The service refuses first, with
    the numbers the operation was judged against, so a future screen can
    say what happened instead of surfacing a database error.
    """

    def __init__(self, product_name: str, balance: int, delta: int) -> None:
        """Initialize with the product and the arithmetic behind the refusal.

        Args:
            product_name: Name of the Product whose balance would go negative.
            balance: The current balance the operation started from.
            delta: The signed change the operation tried to apply.
        """
        self.product_name = product_name
        self.balance = balance
        self.delta = delta
        super().__init__(
            f"La operación dejaría el saldo de '{product_name}' en "
            f"{balance + delta} unidades. El saldo actual "
            f"es {balance} unidades y el cambio solicitado es {delta:+d}."
        )


class PriorGenerationReturnError(SnackSalesError):
    """Raised when a sale return targets a Sale from a closed generation.

    The pending deduction is computed only over the *current* control
    generation (BR-028), so merchandise that a Sale deducted under a
    generation that has since closed has nothing left to return here: its
    deduction belongs to history and history is untouchable (BR-031). The
    physical reality is still captured, but through the other door - a
    physical entry that keeps the commercial reference
    (``register_entry(origin="sale_return")``) - so the refusal
    names the right path instead of silently mis-recording a return that
    would corrupt a closed generation's arithmetic.
    """

    def __init__(
        self, product_name: str, sale_id: UUID, current_generation: int
    ) -> None:
        """Initialize with the Product, the Sale and the generation in force.

        Args:
            product_name: Name of the Product whose control moved on.
            sale_id: Primary key of the refused Sale, for a future screen.
            current_generation: The control generation currently in force.
        """
        self.product_name = product_name
        self.sale_id = sale_id
        self.current_generation = current_generation
        super().__init__(
            f"La venta {sale_id} descontó el producto '{product_name}' en una "
            "generación de control anterior (la vigente es la "
            f"{current_generation}). Esa mercancía se registra como una entrada "
            "física asociada a la venta de origen, nunca como devolución de venta."
        )


class SaleReturnExceedsPendingError(SnackSalesError):
    """Raised when a sale return exceeds what the Sale still has deducted.

    A return can only consume the pending deduction of the Sale (BR-030):
    units sold and not yet returned inside the current control generation.
    Exceeding it - or returning against a Sale with nothing pending - would
    claim merchandise came back that was never deducted, so the service
    refuses with the numbers the attempt was judged against, leaving no
    movement, no balance change and no audit row.
    """

    def __init__(self, product_name: str, requested: int, pending: int) -> None:
        """Initialize with the Product and the arithmetic behind the refusal.

        Args:
            product_name: Name of the Product being returned.
            requested: Units the return tried to register.
            pending: Units the Sale still has deducted for that Product.
        """
        self.product_name = product_name
        self.requested = requested
        self.pending = pending
        if pending == 0:
            # A cancelled Sale has already restituted its current-generation
            # pending (ADR 0021), so the zero is not an accident and the
            # message must name the reason instead of leaving the caller to
            # guess why nothing is returnable.
            super().__init__(
                "La venta no tiene unidades pendientes de devolución en la "
                "generación vigente. Si la venta fue anulada, la anulación ya "
                "restituyó sus unidades."
            )
            return
        super().__init__(
            f"La devolución de {requested} unidades de '{product_name}' excede el "
            f"pendiente realmente descontado de la venta ({pending} unidades). Solo "
            "puede devolverse la mercancía que la venta todavía tiene descontada "
            "en la generación de control vigente."
        )


class StockMovementWriteError(SnackSalesError):
    """Raised when code attempts to update or delete a StockMovement.

    The movement ledger is evidence of what physically happened, so it
    carries ``AuditLog``'s write-once discipline (ADR 0002): the only
    legal write is appending the next movement (ADR 0016). A divergent
    balance is repaired by an explicit, audited recomputation of the
    *balance*, never by rewriting the history that produced it.
    """


class StockLedgerCorruptError(SnackSalesError):
    """Raised when a repair finds an incident the ledger cannot answer.

    A balance divergence is repairable precisely because the movement
    chain is the truth the balance can be recomputed from. But a stored
    resulting balance that disagrees with its predecessor plus its delta,
    or a movement whose balance or generation cannot be reconciled at
    all, means the *ledger itself* is incoherent (ticket 08): there is no
    trustworthy source to recompute from, so ``repair_stock_balance``
    refuses instead of picking a number, and the incident is left for
    manual investigation. History is never rewritten to make a repair
    possible - no automatic repair path exists anywhere.

    The verdict it carries is the classification the check produced, so
    a caller can report *which* incident was found without re-running the
    statement.
    """

    def __init__(self, product_name: str, verdict: ConsistencyVerdict) -> None:
        """Initialize with the Product and the verdict that refused repair.

        Args:
            product_name: Name of the Product whose ledger is corrupt.
            verdict: The consistency verdict classifying the incident
                (``chain_corruption`` or ``orphan_movements``).
        """
        self.product_name = product_name
        self.verdict = verdict
        super().__init__(
            f"El libro de existencias de '{product_name}' está corrupto: "
            f"{verdict.label}. La reparación fue rechazada porque el propio "
            "libro no es confiable como fuente de verdad. Revisa los "
            "movimientos de este producto manualmente; el historial nunca se "
            "reescribe automáticamente."
        )


class InsufficientStockError(SnackSalesError):
    """Raised when a sale confirmation exceeds the available stock.

    While control is active, ``register_sale`` refuses stock it does not
    have (ADR 0016): the whole confirmation is rejected - never a partial
    Sale and never a silent negative balance - and the error names every
    deficient Product with its shortfall so the Vendor knows exactly what
    is missing. Products without active control never reach this check
    and can never cause a rejection (BR-028).
    """

    def __init__(self, shortfalls: list[StockShortfall]) -> None:
        """Initialize with the per-Product shortfalls that rejected the sale.

        Args:
            shortfalls: One entry per deficient Product, in the order they
                were checked.
        """
        self.shortfalls = shortfalls
        details = "; ".join(
            f"'{s.product_name}' (solicitado {s.requested}, disponible "
            f"{s.available}, faltante {s.shortfall})"
            for s in shortfalls
        )
        super().__init__(
            f"La venta fue rechazada por existencias insuficientes: {details}."
        )


class StockContentionError(SnackSalesError):
    """Raised when a stock lock cannot be acquired (contention or deadlock).

    The only PostgreSQL error codes translated here are the contention and
    deadlock ones (``55P03`` and ``40P01``, ADR 0016); an unrelated database
    error is never laundered into this retryable message, because that would
    hide a genuine bug behind a "try again" that cannot succeed. This one is
    deliberately retryable: another process briefly held the balance row, and
    re-submitting the same confirmation once it is free will succeed.
    """

    def __init__(self) -> None:
        """Initialize with the retryable contention message."""
        super().__init__(
            "Las existencias de uno o más productos las está actualizando otro "
            "proceso en este momento. Vuelve a intentar confirmar la venta en "
            "unos segundos."
        )
