"""Read-only reports app.

SnackSales does not define its own models here. Reports are computed via
read-only queries against existing domain models (sales, receipts, clients,
products). Any aggregation or filtering logic belongs in services.py.
"""
