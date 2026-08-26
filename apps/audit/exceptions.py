"""Domain exceptions for the audit domain."""

from core.exceptions import SnackSalesError


class AuditLogWriteError(SnackSalesError):
    """Raised when code attempts to update or delete an AuditLog."""
