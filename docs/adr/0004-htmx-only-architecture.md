# 0004 — HTMX-Only Architecture (No DRF in MVP)

Use Django Views + Templates + HTMX for all user-facing interactions. Do not include Django REST Framework in the MVP.

HTMX sends requests directly to Django views that return HTML fragments or full pages. This eliminates the need for a separate API layer, JSON serialization, and frontend state management. Business logic lives in service modules decoupled from the HTTP layer, so DRF can be added later if a mobile app, external integration, or public API is needed — without moving business logic into views.

Considered options: DRF as an internal API for HTMX (adds serialization overhead with no benefit) vs DRF as a full API with templates as secondary (unnecessary complexity for an MVP where the only clients are browser-based). The HTMX-only approach minimizes surface area and development time.

Consequences: no REST API is exposed in the MVP. If one is needed later, it requires creating DRF views/serializers that call the same service layer. The trade-off is deliberate: less infrastructure now, symmetric cost later if the need materializes.
