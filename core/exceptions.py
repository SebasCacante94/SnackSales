"""Base exception hierarchy for SnackSales.

All business-logic errors should inherit from SnackSalesError
so views can catch a single base type or specific subtypes.
"""


class SnackSalesError(Exception):
    """Base exception for all SnackSales domain errors."""
