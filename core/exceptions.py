"""Base exception hierarchy for SnackSales.

All business-logic errors should inherit from SnackSalesException
so views can catch a single base type or specific subtypes.
"""


class SnackSalesException(Exception):  # noqa: N818
    """Base exception for all SnackSales domain errors."""
