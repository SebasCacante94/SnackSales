# 0002 — Independent AuditLog Model

Use an independent `AuditLog` model rather than field-level mixins (e.g. `created_by`, `updated_by`) or manual calls from every view.

The PRD requires tracking who changed what, when, with old and new values — per field. A mixin with `created_by`/`updated_by` only tells you who last touched a record, not what changed or what it was before. Manual audit calls from views are error-prone and depend on developers remembering to add them. An independent model with a service layer and selective signals provides consistent, granular, immutable audit records without scattering audit logic across the codebase.

Consequences: audit events for business-critical operations (sale cancelled, price changed, permissions modified) are recorded via an explicit service. CRUD operations on audited entities use signals as an auxiliary mechanism. AuditLog is write-once from the application layer — no user-facing edit or delete.
