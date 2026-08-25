# 0005 — Mutable Sale Lifecycle with Status Field

Sales are mutable records with a `status` field (`active` → `modified` | `cancelled`). Modifications edit the sale in-place; there is no versioning or draft state.

The business flow is a vendor in the field with a customer present — they create and confirm a sale immediately, with no draft stage. If they need to correct something moments later, they modify the existing sale. This is simpler to implement and reason about than immutable versioning (which would require linking related sales and complicating receipt numbering). The AuditLog captures every field change, providing full traceability without duplicating sale records.

Considered options: immutable sales with version linking (more traceable but over-engineered for this scale), or draft states (unnecessary given the field workflow). The mutable approach is the simplest correct model.

Consequences: modifications are unlimited in count and have no time limit (BR-008). The `modified` status indicates at least one modification occurred but does not track how many times. The vendor who originally registered the sale is preserved even if their account is later deactivated.
