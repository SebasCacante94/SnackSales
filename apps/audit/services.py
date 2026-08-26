"""Application-layer services for the audit domain.

AuditLog rows are write-once from the application layer. Services here
handle creation of audit records, but must never provide update or
delete operations (ADR 0002).
"""
