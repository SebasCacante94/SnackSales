# Spec: SnackSales MVP — Sistema completo de ventas para microempresa de snacks

## Problem Statement

Una microempresa de snacks opera con facturación física informal, sin formato estandarizado, lo que dificulta llevar control confiable de ventas, precios diferenciados por cliente y contabilidad. No existe sistema digital de respaldo; el papel es la única fuente de verdad. Se necesita digitalizar el proceso de venta en campo (vendedores en celular) y la gestión administrativa (clientes, productos, precios, usuarios), estableciendo el comprobante digital como fuente de verdad de las ventas.

## Solution

Sistema web con Django backend y Django Templates + HTMX + Tailwind CSS frontend. La gestión administrativa de Usuarios (alta con invitación, edición, activación/desactivación y permisos individuales) y de Clientes, Productos y Listas de precios es una interfaz propia integrada al Application Shell (gestión de Usuarios y pantalla de permisos; ADR 0007, ADR 0008, ADR 0009). La consulta de auditoría es una pantalla de solo lectura dentro del mismo shell (ADR 0012); Django Admin queda reservado al Superusuario técnico como consola (ADR 0014). Los vendedores registran ventas en campo desde su celular mediante una interfaz custom optimizada para velocidad. Cada venta genera atómicamente un comprobante digital HTML con número secuencial inmutable. Toda operación sensible queda registrada en un AuditLog inmutable.

## User Stories

### Autenticación y acceso

1. As an Administrator, I want to create vendor accounts with email and initial password, so that vendors can access the system from their phones
2. As an Administrator, I want to deactivate a vendor's account without deleting it, so that their sales history is preserved while revoking access
3. As a Vendor, I want to log in with my email and password, so that I can access the sales interface from my phone
4. As any User, I want to reset my password via email, so that I can regain access if I forget it
5. As an Administrator, I want to assign permissions to individual users beyond their group defaults, so that I can handle exceptional cases
6. As an Administrator, I want to see all users with their active/inactive status and group membership, so that I can manage access centrally
7. As a deactivated User, I want the system to clearly inform me that my account is inactive when I try to log in, so that I know why I cannot access the system
8. As a Vendor with an active session, I want to complete my current sale even if my account is deactivated afterward, so that I am not interrupted mid-operation

### Gestión de clientes

9. As an Administrator, I want to create a Client with **business name (nombre comercial)**, **owner/contact first name (primer nombre)**, **owner/contact first last name (primer apellido)**, address, municipality, department, contact info, and optional NIT, plus optional second name (segundo nombre) and second last name (segundo apellido), so that I can register the businesses we sell to and identify their owners
10. As an Administrator, I want to assign a PriceList to each Client (defaulting to the predetermined list), so that the correct prices are applied during sales
11. As an Administrator, I want to edit an existing Client's details including their assigned PriceList and all name fields, so that I can keep information current
12. As an Administrator, I want to deactivate a Client without deleting it, so that historical sales remain intact while preventing new sales to that Client
13. As an Administrator, I want the system to enforce that every Client always has exactly one PriceList assigned, so that price resolution never fails
14. As an Administrator, I want to see a list of all Clients with search and filters, so that I can find and manage them efficiently
15. As an Administrator, I want to explicitly reassign a Client to a different active PriceList through a dedicated operation, so that price list changes are deliberate and auditable

### Gestión de productos

15. As an Administrator, I want to create a Product with name, optional description, and optional photo, so that the catalog of sellable snacks is maintained
16. As an Administrator, I want to edit an existing Product's details, so that I can keep the catalog accurate
17. As an Administrator, I want to deactivate a Product without deleting it, so that historical sales remain intact while preventing new sales of that Product
18. As an Administrator, I want to see a list of all Products with search, so that I can manage the catalog efficiently
19. As an Administrator, I want to upload a photo for a Product using Django's storage abstraction, so that images are managed portably

### Gestión de listas de precios

20. As an Administrator, I want to create a PriceList with a descriptive name, so that I can organize pricing by customer segments
21. As an Administrator, I want to add PriceListItems (product + price) to a PriceList, so that each Product has a defined price in that list
22. As an Administrator, I want to mark exactly one PriceList as the default (fallback), so that products without a price in a Client's list resolve to the default price
23. As an Administrator, I want to assign a PriceList to one or more Clients, so that each Client gets the correct pricing
24. As an Administrator, I want to edit prices within a PriceList, so that I can adjust pricing over time
25. As an Administrator, I want the system to prevent duplicate Product entries within the same PriceList, so that price resolution is unambiguous
26. As an Administrator, I want to see which Clients are assigned to each PriceList, so that I understand the impact of price changes

### Registro de ventas (vendedor en campo)

27. As a Vendor, I want to search and select a Client by **business name (nombre comercial)** (showing business name, address, municipality, and contact), so that I can quickly identify the customer I am visiting
28. As a Vendor, I want to see only active Clients in the search results, so that I cannot accidentally sell to a deactivated Client
29. As a Vendor, I want to see available Products with name, photo (if exists), and resolved price for the selected Client, so that I know what I can sell and at what price
30. As a Vendor, I want Products without a resolvable price (neither in the Client's list nor the default list) to be excluded from the available list, so that I cannot add them to a sale
31. As a Vendor, I want to add Products with quantities to the sale, so that I can build the order
32. As a Vendor, I want to see the running total of the sale as I add Products, so that I know the amount before confirming
33. As a Vendor, I want to confirm the sale with a single action, so that the transaction is recorded quickly while the customer is present
34. As a Vendor, I want the sale to be created as `active` immediately with no draft state, so that there is no ambiguity about whether the sale was recorded
35. As a Vendor, I want the Receipt to be generated in the same transaction as the Sale, so that every sale has a receipt and no orphaned records exist
36. As a Vendor, I want the Receipt number (YYYY-NNNNN) to be generated atomically and concurrently-safe, so that duplicate numbers never occur even with multiple vendors selling simultaneously
37. As a Vendor, I want the system to validate that the Client is still active at confirmation time (not just at selection time), so that stale selections are caught
38. As a Vendor, I want to see a clear error message if the Client was deactivated between selection and confirmation, so that I know why the sale cannot proceed
39. As a Vendor, I want the unit price of each SaleItem to be frozen at the moment of sale, so that later PriceList changes do not affect historical sales
40. As a Vendor, I want the system to calculate subtotals and total automatically, so that I do not make arithmetic errors

### Modificación y anulación de ventas

41. As a Vendor, I want to see my registered sales in a "My Sales" list with status visible, so that I can track what I have sold
42. As a Vendor, I want cancelled Sales to appear as read-only in my list, so that I have visibility of my full history
43. As a Vendor, I want to modify an active or modified Sale (unlimited times), so that I can correct errors made in the field
44. As a Vendor, I want to add only currently active Products when modifying a Sale, so that I cannot reintroduce discontinued Products
45. As a Vendor, I want inactive Products that are already in a Sale to remain visible as historical records during modification, so that the original sale content is preserved
46. As a Vendor, I want to cancel (void) a Sale, changing its status to `cancelled`, so that incorrect sales are marked as void without being deleted
47. As a Vendor, I want to be blocked from modifying or cancelling Sales registered by other Vendors, so that ownership boundaries are enforced
48. As an Administrator, I want to modify or cancel any Sale regardless of which Vendor registered it, so that I have full operational control
49. As an Administrator or Vendor, I want modifications and cancellations to be recorded in the AuditLog with field-level detail, so that there is full traceability

### Comprobante digital

50. As any authorized User, I want to access a Receipt via a URL, so that I can view it in a browser
51. As any authorized User, I want the Receipt to display correctly on both desktop and mobile screens, so that it is readable in any context
52. As any authorized User, I want the Receipt to have a clean print layout using `@media print`, so that Ctrl+P produces a usable paper copy
53. As any authorized User, I want the Receipt to show: receipt number, date/time, **Client info (business name, owner full name, NIT, address, municipality - department, phone)**, Vendor name, line items (product name, quantity, unit price, subtotal), and total, so that all relevant sale information is captured
54. As any authorized User, I want the Receipt to NOT contain fiscal data (NIT del negocio, resolución DIAN, etc.), so that it is clearly an internal document

### Consulta de ventas (administrador)

55. As an Administrator, I want to see a list of all Sales with filters by date, Client, and Vendor, so that I can analyze sales activity
56. As an Administrator, I want to see aggregated totals (count and monto total) on the filtered list, so that I have a quick financial overview
57. As an Administrator, I want to view the detail and Receipt of any individual Sale, so that I can inspect specific transactions
58. As an Administrator, I want Sales to be queryable by status (active, modified, cancelled), so that I can filter operational vs voided transactions

### Gestión de permisos

59. As an Administrator, I want to view a user's effective permissions (inherited from Groups + direct permissions), so that I understand what they can do
60. As an Administrator, I want to activate or deactivate individual permissions for a user, so that I can handle exceptional access needs
61. As an Administrator, I want permission changes to be recorded in the AuditLog, so that there is accountability for access modifications
62. As the system, I want the permission catalog to be defined declaratively in code with codenames like `sales.create`, `customers.edit`, etc., so that new permissions can be added without structural changes

### Dashboard del administrador

63. As an Administrator, I want to see a dashboard with: sale count for current month, total sales amount for current month, active Client count, active Product count, and links to admin modules, so that I have an overview of business activity
64. As an Administrator, I want the dashboard metrics to load on page entry (no auto-refresh), so that the initial view is sufficient for a quick check

#### Dashboard scope extension (approved 2026-10)

> Stories 63-64 above are the original MVP dashboard (four metrics, no charts). Charts and rankings were explicitly out of scope in the original MVP ("Dashboards with charts or advanced analytics"). The following stories are a **dated scope extension** approved by the product owner; they are not retroactively part of the original MVP scope.

89. As an Administrator, I want to switch the dashboard period between "Hoy", "Últimos 7 días" and "Este mes" (default "Este mes") through `?periodo=...`, so that the sales figures reflect the window I care about
90. As an Administrator, I want every sales metric compared against the equivalent immediately-preceding period (previous calendar day, previous 7 calendar days, equivalent days of the previous month), so that I can tell whether the business is improving without a misleading comparison
91. As an Administrator, I want a "Valor promedio por venta registrada (incluye anuladas)" figure (period importe / period sale count, "—" when there are no sales), so that I can gauge average sale size with an honest label
92. As an Administrator, I want the daily importe associated with registered sales shown as a server-generated SVG trend for "Últimos 7 días" and "Este mes" (no chart for "Hoy"), with an accessible description and an equivalent data table, so that I can spot the sales trajectory
93. As an Administrator, I want a top-5 "Ventas por vendedor" ranking for the selected period, each row linking to the admin sales list pre-filtered by vendor and dates, so that I can drill into performance
94. As an Administrator, I want a top-5 "Productos más vendidos" ranking ordered by units sold (ties: importe descending, then name ascending) showing units and importe, without inventing a product filter, so that I can see which products move
95. As the system, I want every dashboard section gated by the effective permission that owns its data (`sales.view_all`, `customers.view`, `products.view`) with unauthorized providers never invoked, so that a partially revoked Administrator never receives data they cannot read
96. As the system, I want dashboard hub access (including the sidebar "Dashboard" entry) to stay a role decision while section content follows effective permissions, so that role and permission are never conflated
97. As an Administrator, I want the dashboard module cards to link to the custom shell screens instead of Django Admin changelists, so that every card is reachable for the business Administrator
98. As an Administrator, I want the dashboard rendered in a single synchronous request with no per-widget HTMX loads, no auto-refresh and no refresh button, so that vendor sale registration never competes with dashboard aggregation

### Auditoría

65. As an Administrator, I want to query the AuditLog to see who changed what, when, with old and new values, so that I have accountability
66. As the system, I want AuditLog records to be immutable (no edit or delete from the application), so that the audit trail is tamper-proof
67. As the system, I want one AuditLog record per modified field on UPDATE operations, so that changes are granular and traceable
68. As the system, I want semantic actions like `SALE_CANCELLED`, `PRICE_CHANGED`, `PERMISSION_CHANGED`, `USER_DEACTIVATED` to be supported in addition to field-level changes, so that business events are clearly represented
69. As the system, I want AuditLog entries for: Sale creation/modification/cancellation, PriceList creation/price changes/default status changes/deactivation/reactivation, User creation/deactivation, Client creation/edit/deactivation/PriceList assignment, Product creation/edit/deactivation/reactivation, and Permission changes

### Ciclo de vida de listas de precios

70. As an Administrator, I want to deactivate a PriceList without deleting it, so that its prices stop being assignable while its row, UUID, items, and history are preserved
71. As an Administrator, I want the system to reject deactivating the default PriceList, so that the price-resolution fallback is never removed
72. As an Administrator, I want the system to reject deactivating a PriceList assigned to Clients, so that clients' commercial conditions never change silently and I reassign affected Clients explicitly first
73. As an Administrator, I want to reactivate a previously deactivated PriceList, so that I can bring a list back into use
74. As the system, I want at most 5 active PriceLists at any time (the default counts toward the cap), so that the pricing catalog stays manageable
75. As the system, I want the active cap to be enforced even under concurrent create/reactivate operations, so that it can never be exceeded

### Integridad del registro de ventas

76. As a Vendor, I want to remove a line from a Sale I am modifying, so that a product added by mistake can be taken out (a Sale can never be emptied of all products)
77. As a Vendor, I want the Client of an existing Sale to be unchangeable, so that a Sale can never be reassigned to a different store
78. As a Vendor, I want to be told that the Sale changed underneath me when someone else modified it first, so that my edits are never silently overwritten
79. As a Vendor, I want a closed-list reason when cancelling a Sale, with a mandatory note for "otro", so that the reason for each void is later reviewable
80. As a Vendor, I want quantities limited to 1..999 units, so that an obvious typing error cannot register a 1000-unit order
81. As a Vendor, I want a retried confirmation to return the Sale I already registered, so that a double tap or a dropped connection never registers the same sale twice
82. As any authorized User, I want the Receipt to keep the Client, Product and Vendor names as they were at the moment of the Sale, so that renaming an entity never rewrites history
83. As any authorized User, I want the Receipt to be rendered when it is requested rather than stored as HTML, so that a later template fix also reaches old receipts

### Perfil propio (usuario autenticado)

84. As an authenticated User, I want to edit my own first name and last name from a "Mi perfil" screen, so that I can keep my personal data current without an Administrator doing it on my behalf
85. As an authenticated User, I want to change my own password from that screen, so that I can rotate it from inside the system instead of relying on the lost-access email reset flow
86. As the system, I want each changed identity field and a password change to be recorded in the AuditLog with the User themselves as the actor, so that self-service changes stay accountable
87. As an authenticated User, I want my current session to survive a password change while my other sessions are invalidated, so that I stay signed in here but an exposed session elsewhere does not
88. As any authenticated User, including one with no effective catalog permission, I want a static "Mi perfil" entry in the sidebar (above "Cerrar sesión") and a desktop header link to it, so that the screen is always reachable

## Implementation Decisions

### Stack and architecture

- Backend: Python + Django + PostgreSQL + uv + Ruff + pytest/pytest-django + MyPy
- Frontend: Django Templates + HTMX + Alpine.js + Tailwind CSS + Flowbite (visual base only, no JS)
- No DRF in MVP; all HTTP interactions via Django Views returning HTML (full pages or fragments)
- Business logic decoupled from Views in service modules, enabling future DRF addition without moving logic
- Django Admin is a technical-superuser-only surface for users, clients, products, price lists and the read-only AuditLog (ADR 0014); the primary audit query surface for the business roles is the custom shell screen (ADR 0012)
- Custom Templates + HTMX for sales flow and all non-Admin screens (vendor experience, admin dashboard, admin sale list, administrator user management, administrator client management - ADR 0007, administrator product management - ADR 0008, administrator price list management - ADR 0009, administrator audit query - ADR 0012, and the self-service profile screen - ADR 0013)
- Language: English for code (models, variables, enums), Spanish for UI/messages

### Application Shell

- Single `templates/base.html` defines the persistent application shell: sidebar + header + `<main id="main-content">`. All authenticated pages extend this shell. Login and password reset are standalone (outside the shell).
- **HTMX navigation:** `hx-boost="true"` on `<body>` with `hx-select="#main-content"`. Every view returns a full page. HTMX intercepts navigation, downloads the full page, extracts `#main-content`, and swaps it into the DOM. URL updates and browser Back/Forward work correctly. Progressive enhancement: without JavaScript, full-page navigation works. Defined in ADR 0006.
- **Title synchronization:** Each page's `<main>` carries `data-page-title` (from `NavItem.label` or contextual text for secondary pages). After HTMX swap, Alpine.js reads `data-page-title` and updates `#page-title` in the header. Document title is not modified via OOB.
- **Sidebar:** rendered once via `{% include %}` in `base.html`. Receives `tuple[SidebarGroup, ...]` from `sidebar_groups_for()`. Admin sidebar has categorized groups (GENERAL, VENTAS, CATÁLOGO, CLIENTES, ADMINISTRACIÓN); Vendor sidebar is flat. Categories are static labels (not expandable); only categories with visible items are rendered.
- **Sidebar responsive behavior:** Desktop (>= 1024px): inline, 250px expanded / 72px collapsed, toggle at bottom, state in `localStorage`. Mobile/tablet (< 1024px): drawer overlay, 280px, state in Alpine.js (`mobileDrawerOpen`), independent from desktop state. Drawer closes immediately on item selection.
- **Sidebar active item:** left border accent + text/icon in accent color. `active_nav` is the source of truth defined by Django (declared in each view's context); Alpine.js reflects it via exact `data-nav-name` matching on the sidebar links. No URL-prefix, `startswith`, `includes`, or other heuristics.
- **Sidebar collapsed state:** centered icons, no category labels, native tooltip/aria-label for identification. Toggle and logout shown as icons only.
- **Sidebar logout:** confirmation trigger at the bottom, visually separated from nav items. Icon + text when expanded; icon only when collapsed. The request itself is unchanged - a POST to `accounts:logout` that redirects to the login screen - but it now travels through the shared confirmation dialog in `mode="form"`, because ending a session is a side effect a mis-click should not cause silently. Two details are deliberate: focus starts on **Cancel** (signing out is incidental, so the safe action is the one under the caret) and the trigger opts into the dialog's double-submit guard, since a session-ending POST must be sent exactly once. This is the only trigger that opts in.
- **Header:** Desktop: section title (`#page-title`) + user name. Mobile: hamburger + section title, no user name. Hamburger visible only when sidebar is in drawer mode.
- **Loading indicator:** subtle indicator during HTMX navigation. Alpine.js reacts to HTMX lifecycle events. Content remains visible while loading.
- **Data model:** `NavItem` carries `codename`, `label`, `url_name`, `icon` (Heroicons SVG reference), `category` (nullable). `SidebarGroup` carries `label: str | None` and `items: tuple[NavItem, ...]`. `sidebar_groups_for()` returns `tuple[SidebarGroup, ...]`, pre-filtered by effective permissions and pre-grouped by category (`nav_items_for()` returns the flat, ungrouped `list[NavItem]` for workspace/module cards). Active state is view-declared: each view passes `active_nav` as the matching item's unique `url_name`, never its `codename` (two sidebar items share `sales.view_all` - "Dashboard" and "Ventas" - so codename matching would highlight two items).
- **Heroicons:** SVG inline in templates. `NavItem.icon` is static metadata (e.g., `"users"`, `"shopping-cart"`), not a user preference. No npm package needed.
- **HTMX loading:** single load in `base.html`. Per-page CDN loads in `create.html` and `modify.html` are removed.
- **Alpine loading:** through partials, never per page. `templates/components/alpine_focus.html` (the `@alpinejs/focus` plugin) is included *before* `templates/components/alpine.html` (the core) because the core auto-starts on a microtask and dispatches `alpine:init`; anything registering an Alpine plugin must already be on the page by then. The shell passes `focus=True` and the standalone login page passes `focus=False` **explicitly**: a Django `{% include %}` inherits the parent context, so an omitted `focus` silently means "no plugin" and would leave `x-trap` with nothing to show for it. The login page needs the core only, having no dialog to trap. Both scripts are CDN pins, deferred, loaded once.
- **Password field component** (`templates/components/password_field.html`): one show/hide toggle plus Caps Lock hint for every screen that takes a password - login today, and later the reset/change screens. It is a raw `<input>` rather than a Django Form field because a toggle button cannot be expressed through the Forms API widget layer; callers pass plain values. Parameters (all optional): `name`, `id`, `label`, `autocomplete` (`current-password` by default, `new-password` for the reset screens), `value`, `placeholder`, `required` (**default true**), `autofocus`, `input_class`, `errors`. Three details are load-bearing: `value` is never passed by the login form, so a failed attempt cannot echo the password back; the `required` test is `{% if required is not False %}` rather than a plain truthiness check, because an omitted parameter resolves to an empty string - falsy - which would silently drop a documented-by-default attribute; and `errors` (an `ErrorList` or any list of messages) is optional and backwards compatible - when non-empty the messages render under the field in a `role="alert"` element with an id derived from the input's own id, and the input gains `aria-invalid` plus `aria-describedby` pointing at it, while an empty list or an omitted parameter renders identically to before. The `value` attribute is still omitted whenever the caller does not pass one, so an error render can never repopulate a rejected password. The toggle is a real `<button type="button">` (Tab-reachable and Enter/Space-operable with no key handling of our own) exposing its state through `aria-label` and `aria-pressed`. The Caps Lock hint is bound to `keydown`/`keyup` on the window - not `focusin`, because a `FocusEvent` has no `getModifierState` and calling it would throw - and it is `aria-live` but never focusable, since a hint that steals the caret mid-typing is worse than no hint.
- **Django Admin boundary:** Django Admin is a technical-superuser-only surface (ADR 0014): reachable only by the technical superuser (`is_active=True` and `is_superuser=True`; `is_staff` alone is not sufficient). Admin pages trigger full navigation (out of the shell) and are a separate system. The business roles (`Administrador`, `Usuario general`) never reach the Admin; their CRUD lives in the shell surfaces. `UserAdmin`, `ClientAdmin`, `ProductAdmin`, `PriceListAdmin` and `AuditLogAdmin` remain registered as the superuser console; no new module migrates out of Admin in this change. Admin-side navigation that pointed into the business shell (the "Volver a SnackSales" link and Admin sidebar items targeting shell routes) is reconciled with the boundary, since the superuser is denied those routes. See "Django Admin and the technical-superuser boundary (ADR 0014)" below.
- **Permissions and sidebar:** the sidebar renders items based on effective catalog permissions. It is never a security boundary; the backend always validates. The sidebar does not auto-refresh on HTMX navigation (requires full page reload to reflect permission changes). This is acceptable because permission changes are rare and the backend enforces access regardless.
- **Django messages:** rendered inside `#main-content` per page. Not persistent across navigation. Each page shows its own messages on load.
- **Vendor workspace:** landing page with greeting and action cards is maintained (intentional redundancy with sidebar). No new metrics or features added in this phase.
- **Admin dashboard:** full module grid + metrics maintained (intentional redundancy with sidebar).
- **Component responsibilities:** Tailwind CSS = styles; Flowbite = visual base / markup reference (no JavaScript); Alpine.js = sidebar state, drawer, title sync, loading indicator; HTMX = partial navigation; Django = rendering, authorization, navigation source of truth.
- **Permission management screen:** `accounts:user_permissions` lives inside the shell (extends `base.html`), reached from the custom User detail. `data-page-title` is contextual (e.g., "Permisos de Juan Pérez"). It renders exactly the six `Usuario general` baseline permissions as revoke/restore toggles (never `*_all`, `sales.export`, admin codenames, nor the rest of the catalog); the effective semantics `(Group ∪ direct grants) − revokes` is preserved. There is no `grant` action and no global Save button: restoring is the exact inverse of revoking.

### Django Admin and the technical-superuser boundary (ADR 0014)

- Django Admin is a technical-superuser-only surface: access requires `is_active=True` and `is_superuser=True`; `is_staff` alone is not sufficient. The business roles (`Administrador`, `Usuario general`) work exclusively in the Application Shell and never reach the Admin. The superuser does not use the business UI.
- Mechanism: `SnackSalesAdminSite(AdminSite)` registered through `AdminConfig.default_site`, keeping the `admin` name and namespace so existing URLs and registrations are unchanged. It overrides `has_permission` (blocks every internal Admin page for a non-superuser) and `login_form` (rejects a non-superuser at the login form explicitly, because Django's stock `AdminAuthenticationForm` checks only `is_staff`). Both are enforced server-side and tested both through the form and through direct page access.
- Business-route boundary: a middleware implementing `process_view()` (registered after `AuthenticationMiddleware`), fail-closed, denies the technical superuser every non-exempt, non-Admin route by method: `GET`/`HEAD` → `302` to `/admin/`; `POST`/`PUT`/`PATCH`/`DELETE` → `403`; `OPTIONS` → `403` and never redirected. The view never runs and no side effect occurs. A route added later is denied to the superuser until deliberately exempted.
- Exemptions (verified against the real URL surface, never assumed): the `admin` namespace; the six authentication endpoints (`accounts:login`, `accounts:logout`, `accounts:password_reset`, `accounts:password_reset_done`, `accounts:password_reset_confirm`, `accounts:password_reset_complete`); static assets (served by `WhiteNoiseMiddleware` before URL resolution, so the hook never sees them); and the `MEDIA_URL` prefix in `DEBUG` (Django Admin loads uploaded product photos via `photo.url`). The media exemption is strictly the media prefix and never a business view. No infrastructure/health route exists in the project, so none is exempted. The general permission-catalog bypass in `has_permission`/`get_effective_permissions` is untouched.
- Login dispatch by account state: technical superuser → `/admin/`; member of `Administrador` → `/panel/` (administrative dashboard); member of `Usuario general` → `/panel/` (vendor workspace); no business Group → `/panel/` with no effective business privileges; member of both Groups → `Administrador` wins. Opening `/panel/` is not authorization to operate: a no-role account sees the empty workspace but holds no effective permission and cannot execute an operation through a direct business URL. No "no access" screen is introduced.
- `is_staff` target state: technical superuser `True`; `Administrador`, `Usuario general` and no-role `False`. Aligning an existing staff non-superuser account is an operational data edit performed only after both boundaries are implemented and verified - no data migration and no management command.
- Registrations unchanged: `UserAdmin`, `ClientAdmin`, `ProductAdmin`, `PriceListAdmin` (with its `PriceListItem` inline) and the read-only `AuditLogAdmin`. No `Sale`/`SaleItem`/`Receipt` admin is added. Managing Administrators and their privileges stays exclusive to the superuser through Admin.
- `CatalogPermissionAdminMixin` has been retired and removed (ADR 0014): in a superuser-only Admin it was inert because a superuser bypasses the catalog, so its hooks fell back to Django's default model permissions. Its removal is dead-code elimination, **not** a security guarantee - Django's default model permissions depend on the acting user's effective permissions; the real denial guarantee is the site-level `has_permission` boundary. Defense-in-depth tests are preserved: the Admin privileged-field hiding for `UserAdmin` and the read-only immutability of `AuditLogAdmin`.

### User management (Administrator)

- User CRUD is custom Django Templates + HTMX inside the shell, the fourth module to migrate from Django Admin (after Clients - ADR 0007, Products - ADR 0008 and Price lists - ADR 0009). `UserAdmin` remains registered only as the technical-superuser-only surface (ADR 0014); the shell dashboard module card points to `accounts:users_list`.
- Routes: `accounts:users_list` → `/usuarios/`, `accounts:users_detail` → `/usuarios/<uuid>/`, `accounts:users_create` → `/usuarios/nuevo/`, `accounts:users_update` → `/usuarios/<uuid>/editar/`, `accounts:users_activation` → `/usuarios/<uuid>/activacion/`, `accounts:user_permissions` → `/usuarios/<uuid>/permisos/`, and the POST endpoint `accounts:users_toggle_status` → `/usuarios/<uuid>/estado/`. English URL names, Spanish paths. All screens declare `active_nav = "accounts:users_list"`; highlighting is exact-match reflection of `active_nav`, no URL heuristics.
- Scope: the module manages only General Users - members of the `Usuario general` group that are neither superusers nor members of `Administrador`. A non-General target (an Administrator or a superuser) and the actor themselves are always a 404 on these routes; the actor is also excluded from the list.
- Derived states (`UserStatus` in `apps/accounts/services.py`): `ACTIVE` ("Activo"), `PENDING_INVITATION` ("Invitación pendiente", an active account with an unusable password) and `INACTIVE` ("Inactivo"). `INACTIVE` wins over the password dimension. No template re-derives the condition; the list, detail and action matrix speak this one vocabulary.
- List (`accounts:users_list`, gated by `users.view`): search over name and email, filter by derived state (default "Activos", plus "Pendientes"/"Inactivos"/"Todos") and numbered pagination; list state lives in the query string and any change resets to page 1; two visually distinct empty states.
- Create - invitation (`accounts:users_create`, gated by `users.create`): `create_general_user(...)` atomically creates a General User with `set_unusable_password()`, `is_active=True`, the `Usuario general` group and a `USER_CREATED` audit row, and never handles a password. The form takes first name, last name and email only (all required, email unique); success is PRG to the detail, which shows the "Invitación pendiente" badge and the activation-link action.
- Activation screen (`accounts:users_activation`, gated by `users.view`): builds the single-use Enlace de activación with Django's own `default_token_generator` + `uidb64`/`token` against `accounts:password_reset_confirm` (no parallel token flow, no `SITE_URL`), shows it read-only with a copy button and lets the Vendor set their own password. The confirmation view refuses an inactive account.
- Edit (`accounts:users_update`, gated by `users.update`): first name, last name, email only - never password, group, permissions or `is_active`.
- Status toggle (`accounts:users_toggle_status`, gated by `users.deactivate`): `action=activate|deactivate` through `activate_user`/`deactivate_user` (idempotent, audited); confirmation uses the shared confirmation component.
- Permissions screen (`accounts:user_permissions`, gated by `users.permissions`): exactly the six `Usuario general` baseline permissions rendered as revoke/restore toggles - see "Permission management screen" above. Each real change emits one `PERMISSION_CHANGED` AuditLog row; a revoked row shows "Revocado el [fecha] por [autor]" when an audit author exists. The POST answers the affected row fragment for an HTMX `outerHTML` swap and falls back to PRG without the HTMX header.
- Access gates are the catalog codenames (`users.view`, `users.create`, `users.update`, `users.deactivate`, `users.permissions`) via the shared `require_catalog_permission` decorators, never Django's auto-generated model permissions.

### Self-service profile ("Mi perfil", ADR 0013)

- `accounts:my_profile` (`/mi-perfil/`, English URL name and Spanish path like the sibling modules) is a self-service surface inside the Application Shell, served by `MyProfileView`. It is **not** a module migrating out of Django Admin - it is a new capability of every active account. The screen declares `active_nav = "accounts:my_profile"` and `data-page-title` "Mi perfil"; an anonymous request is redirected to the login.
- **Capability, not permission.** The screen is reachable by any authenticated User, including one who effectively holds no catalog permission. It is not gated by `require_catalog_permission`, adds no codename to the catalog and no role gate; authentication is the only barrier. The ADR 0013 reversal moves profile editing from Out of Scope into the MVP while keeping the "no `UserProfile`" decision (the identity fields already live on the custom `User`, ADR 0001).
- **Read-only identity block.** Nombre, Apellido, Correo and Rol. Rol is derived from real account state through `account_role(user)` (precedence: superuser -> "Superusuario"; member of `Administrador` -> "Administrador"; member of `Usuario general` -> "Usuario general"; otherwise -> "Sin rol asignado"), never a stored value. Correo is read-only with role-dependent help text ("contacta a tu Administrador" for a Usuario general, "contacta a un superusuario" for an Administrador). No date_joined or last_login is shown.
- **Identity write path, narrowed by construction.** `ProfileIdentityForm` carries only `first_name` and `last_name` (both required, stripped). The view calls `update_own_profile(user, *, first_name, last_name, actor)`, which delegates to `update_user` with the User's **current** email and current `is_staff`/`is_superuser`, so a superuser keeps their privileges and can never be demoted. It deliberately does not reuse `update_general_user` (which forces both flags to `False`). The service never changes email, `is_active`, `is_staff`, `is_superuser`, groups or permissions; extra POST keys are ignored by the signature; the edit target is always the User in session, never a value submitted in the request.
- **Identity UX and no-op rule.** An invalid submission (blank name or last name) re-renders the full page with the error inline next to the field, with no HTMX fragment. A valid submission - whether or not anything actually changed - does PRG to `accounts:my_profile` with `messages.success("Datos personales actualizados correctamente.")`. A submission with no real change is a write-free, audit-free no-op but still confirms to the user.
- **Identity audit.** Each changed field is recorded as one `USER_UPDATED` row with `field` = the changed field and `actor` = the User themselves; a no-op writes nothing.
- **Password change, one URL, one discriminator.** The same screen carries a password card (current, new, confirmation). A hidden `form` field discriminates `identity` from `password`; a missing or unknown value answers HTTP 400 without writing or auditing. On GET both forms are unbound; on an invalid POST the submitted form is bound with its errors and the other is left unbound. The card uses Django's `PasswordChangeForm` (current password required, confirmation, the environment's effective validators) and renders the new-password help text from the form itself, never hardcoded rules; it reuses `templates/components/password_field.html` and its optional `errors` parameter.
- **Atomicity and no secrets.** The password save and its single `USER_UPDATED` audit row (`field="password"`, `old_value`/`new_value` null) execute inside one `transaction.atomic()`, mirroring `PasswordResetConfirmView`. If the audit write fails the password change is rolled back and the exception surfaces. No password, hash or token appears in the audit rows or the HTML, on success or error, and no password value is ever repopulated after an error.
- **Session semantics, native only.** A successful change conserves the current session and invalidates the account's other sessions through Django's own mechanism (`PasswordChangeForm.save()` plus `update_session_auth_hash`), with no bespoke session system. Success does PRG to `accounts:my_profile` with `messages.success("Contraseña actualizada correctamente.")` and `messages.info("Por seguridad, se cerraron tus otras sesiones activas.")`.
- **Navigation, static and role-independent.** A static "Mi perfil" entry sits in the sidebar directly above "Cerrar sesión", present in both the Administrator and the Usuario general shells, with `data-nav-name="accounts:my_profile"` so the existing exact-match active highlight works; it reuses the existing user icon, the collapsed tooltip and the mobile drawer close. On desktop the header's user name links to `accounts:my_profile`; the mobile header is unchanged. The entry is deliberately not part of `sidebar_groups_for` (it is not permission-filtered) and adds nothing to the permission catalog.
- **No schema change, no new permission, no new dependency.** No `UserProfile` model, no migration and no external library. `UserAdmin` remains registered and its access is unchanged; the shell screen is the primary self-service surface and Admin keeps the institutional edit paths a superuser still needs.

### Client management (Administrator)

- Client CRUD is custom Django Templates + HTMX inside the shell (ADR 0007). Django Admin remains registered only as the technical-superuser-only surface (ADR 0014); the shell dashboard module card points to `customers:admin_list`.
- Routes: `customers:admin_list` → `/clientes/gestion/`, `customers:detail` → `/clientes/<uuid>/`, `customers:create` → `/clientes/nuevo/`, `customers:update` → `/clientes/<uuid>/editar/`. English URL names, Spanish paths.
- All four screens declare `active_nav = "customers:admin_list"`; highlighting is exact-match reflection of `active_nav`, no URL heuristics.
- List: live HTMX search with debounce over `business_name` + the four owner-name parts + `code` + `nit` (token AND, `icontains`, no accent normalization); filters by status (default "Activos") and PriceList applied via explicit submit; numbered pagination; server-side sorting on Cliente/Código/NIT/Municipio/Lista de precios/Estado via `sort` + `direction` with `aria-sort`, default Cliente ascending. List state lives in the query string (`q`, `status`, `price_list`, `sort`, `direction`, `page`); any change resets to page 1; "Limpiar filtros" clears everything. Two distinct empty states (no Clients exist at all vs. filters produce no results).
- Estado toggle: `POST /clientes/<uuid>/estado/` (`customers:toggle_status`) with `action=activate|deactivate` and `scope=list|detail`, returning a fragment; gated by `customers.deactivate`; the service (`activate_client`/`deactivate_client`) is idempotent and audits atomically. Confirmation via the shared confirmation component (see "Shared confirmation component").
- Forms call the existing services (`create_client`, `update_client`, `assign_client_pricelist` in one transaction when the list changes); default PriceList preselected on create; status is never in the edit form; success redirects to detail with a confirmation message.
- Intra-page interactions (search, sort, pagination, filter apply, toggle) update the list/detail region via HTMX fragments; page-level navigation keeps the full-page + `#main-content` pattern (ADR 0006).

### Product management (Administrator)

- Product CRUD is custom Django Templates + HTMX inside the shell (ADR 0008), the second module to migrate (the sibling of ADR 0007 for Clients). Django Admin remains registered only as the technical-superuser-only surface (ADR 0014); the shell dashboard module card points to `products:admin_list`. The Vendor catalog (`products:list` → `/productos/`) stays untouched: a read-only reference of active Products for any `products.view` holder.
- The module shipped through ADR 0008 as four incremental tickets (detail screen; create with the photo contract; edit with the photo lifecycle; status toggle), each one extending the same placeholder-free route set. This section documents the implemented end-state surface per ADR 0008, exactly as the Clients section documents the completed ADR 0007 surface.
- Routes: `products:admin_list` → `/productos/gestion/`, `products:detail` → `/productos/<uuid>/`, `products:create` → `/productos/nuevo/`, `products:update` → `/productos/<uuid>/editar/`. All screens declare `active_nav = "products:admin_list"`; highlighting is exact-match reflection of `active_nav`, no URL heuristics.
- List: a responsive grid of cards (not a table - Products carry a `photo`, so a visual shelf identifies them faster than rows). Cards show photo (or the inline SVG placeholder `components/product_placeholder.html`), active/inactive status with text (never color alone), name, optional code, and permission-gated actions. Live HTMX search with debounce over `name` + `code` + `description` (token AND, `icontains`, no accent normalization) that swaps **only `#product-grid`** (`hx-select="#product-grid"`, `hx-swap="outerHTML"`, `hx-push-url="true"`, `hx-include="closest form"`) - the surgical swap preserves input focus. Filters by status (default "Activos") applied by explicit submit, never on-change; sorting via a `<select>` + explicit "Ordenar" button (Nombre/Código, A-Z/Z-A, default Nombre ascending, stable `pk` tie-break, backend whitelist). Numbered pagination at 12 per page (`ADMIN_PRODUCT_LIST_PAGE_SIZE = 12`). List state lives in the query string (`q`, `status`, `sort`, `direction`, `page`); any change resets to page 1; a fresh GET restores the same list; "Limpiar filtros" clears everything. Two visually distinct empty states (no Products exist at all vs. filters produce no results).
- Permissions: the surface is gated by `products.view`; create/update/toggle by `products.create`/`products.update`/`products.deactivate`. No role gate (a `Usuario general` holder of `products.view` can technically reach the URL - the role-gated sidebar never navigates them there).
- Photo contract: domain validation in `apps/products/validators.py` (`validate_product_photo`: real content sniff via Pillow, formats JPEG/PNG/WebP, max 5 MB), enforced inside `create_product`/`update_product` and reused by the form. Photo lifecycle in `update_product` via `clear_photo: bool = False` (untouched / replace / remove); old files deleted from storage only after the DB transaction commits; `ProductAdmin.save_model` routes through the same service so Admin stops orphaning files.
- Estado toggle: `POST /productos/<uuid>/estado/` (`products:toggle_status`) with `action=activate|deactivate` and `scope=list|detail`, returning the card or detail fragment; gated by `products.deactivate`; services `activate_product`/`deactivate_product` idempotent and audit atomically. Confirmation uses the **shared confirmation component** (generalized in ADR 0009, out of the Clients-only modal of ADR 0007) - one component serves Clients, Products and Price lists.
- Create/edit: `is_active` is never a form field (products are created active; state changes only through the explicit toggle); success is POST → redirect → GET to `products:detail` with a confirmation message; domain rejections re-render with inline errors.
- No pricing: the Product module never shows a price, never touches `PriceListItem`/`SaleItem`, and deactivating a Product never modifies historical sales (BR-009). Price resolution is a pricing + sales concern.

### Price list management (Administrator)

- Price list management is custom Django Templates + HTMX inside the shell (ADR 0009), the third module to migrate (the sibling of ADR 0007 for Clients and ADR 0008 for Products). `PriceListAdmin` remains registered only as the technical-superuser-only surface (ADR 0014); the shell dashboard module grid points to `pricing:admin_list`. There is no Vendor-facing price list surface: a Vendor only ever sees the resolved price in the sale flow.
- The module is delivered incrementally per ADR 0009. Ticket 01 (the guardian) lands the whole route set, the catalog gates, `active_nav`, the shell placement and the generalized confirmation component. Tickets 02-06 have since filled in the list, the detail screen, create/update, the price grid and the two state endpoints without changing any name, path, permission or `active_nav` decided here; the module is complete.
- Routes: `pricing:admin_list` → `/listas-de-precios/gestion/`, `pricing:detail` → `/listas-de-precios/<uuid>/`, `pricing:create` → `/listas-de-precios/nueva/`, `pricing:update` → `/listas-de-precios/<uuid>/editar/`, `pricing:manage_items` → `/listas-de-precios/<uuid>/precios/`, plus the POST endpoints `pricing:toggle_status` → `/listas-de-precios/<uuid>/estado/` and `pricing:set_default` → `/listas-de-precios/<uuid>/predeterminada/`. English URL names, Spanish paths.
- All screens declare `active_nav = "pricing:admin_list"`; highlighting is exact-match reflection of `active_nav`, no URL heuristics. `pricing:admin_list` is its own CATÁLOGO sidebar entry, separate from the Vendor "Productos" entry.
- Permissions (no role gate): `price_lists.view` reads the list and the detail; `price_lists.create` creates; `price_lists.update` edits; `price_lists.manage_items` gates the price grid; `price_lists.set_default` gates promotion to default; `price_lists.deactivate` is the catalog's soft-deactivation verb and gates the state toggle only.
- List: a table (not a card grid - price lists carry no photo and are compared column-wise: name, code, state, default badge, item count, assigned-client count). Search (`name` + `code`, token AND, `icontains`), status filter (Activas/Inactivas/Todas, default Activas, explicit submit) and numbered pagination live in the query string (`q`, `status`, `page`); any change resets to page 1; "Limpiar filtros" clears everything; a fresh GET restores the same list; two visually distinct empty states. Status is text, never color alone.
- Quota indicator: the active count is legible at a glance on the list header and the detail screen, and the create screen shows it too; the numbers are computed in the view and passed via context (the template receives numbers, it never counts, and the "5" is never duplicated as business logic in view or template). At 5/5 the create screen shows "cupo agotado" and disables the submit **preventively**, while the service (`create_pricelist` -> `PriceListMaxActiveError`) remains the authority for a direct POST, presented as a friendly error. There is no "create inactive" workaround: creating with a full quota is rejected outright.
- Blocking reasons are rendered in place of the disabled action, with no dead buttons and no tooltips: the "Predeterminada" badge replaces "Desactivar" (the default list can never be deactivated, BR-013), "En uso por N clientes" replaces it too (a list assigned to Clients cannot be deactivated, BR-014), and an inactive list offers no promotion at all.
- Detail: the list's metadata plus a "N de M productos activos tienen precio definido" summary built from local counts of this list and the active catalog, and the actions for state, default and the price grid.
- `manage_items` is its own screen (not an inline editor on the detail page): one Product per row, price fixed by the row, with the create/update/remove semantics the services already define (`add_pricelist_item`, `update_pricelist_item`, `remove_pricelist_item`, all auditing `PRICE_CHANGED` atomically). No bulk editing, no product switching, no import. The screen **never resolves or explains the default-list fallback**: "Sin precio en esta lista" is a local statement about that list only, because anything like "it is not in the default list either" would reimplement `resolve_price` in a template.
- State toggle: `POST /listas-de-precios/<uuid>/estado/` (`pricing:toggle_status`) with `action=activate|deactivate`, returning the row or status fragment; gated by `price_lists.deactivate`; `activate_pricelist`/`deactivate_pricelist` are idempotent and audit atomically. `set_default`: `POST /listas-de-precios/<uuid>/predeterminada/` (`pricing:set_default`), gated by `price_lists.set_default`; its effect is bulk-visible across the list, so it ends in POST → redirect → GET to `pricing:admin_list` (PRG) instead of a fragment swap, and only through `set_default_pricelist`.
- State POST contract: both endpoints are POST-only (any other method is 405) and resolve the PriceList before validating the body, so an unknown UUID is 404 regardless of a malformed `action`/`scope`, which are 400. The view never writes `is_active` itself and never re-decides a rule. A domain rejection (`CannotDeactivateDefaultPriceListError`, `PriceListAssignedToClientsError`, `PriceListMaxActiveError`, `CannotPromoteInactivePriceListError`) is translated into friendly feedback rather than raised raw, and the list is left untouched: the toggle renders the domain's own sentence inside the swapped fragment, the promotion reports it as a page-level message on the PRG target. Fragments are bare (no Application Shell, no `data-active-nav`) and a real transition never shares a sentence with a no-op. A swapped row is re-rendered for the same viewer, deriving its other entries from their own codenames, so a swap can neither hide nor invent an entry.
- Anything whose visibility the state changes lives inside the fragment the state swap re-renders. On the detail screen that is why the promotion entry sits in the status area rather than in the header's action group: rendered outside it, a deactivation arriving through `scope=detail` would leave the page offering a promotion `set_default_pricelist` refuses.

### Audit management (Administrator)

- Audit query is custom Django Templates + HTMX inside the shell (ADR 0012), the last Administrator module to migrate from Django Admin (after Clients - ADR 0007, Products - ADR 0008, Price lists - ADR 0009 and Usuarios). It is strictly read-only: it never writes an `AuditLog` row and never reclassifies history (`AuditLog` keeps ADR 0002's single write gate). `AuditLogAdmin` remains registered only as a read-only technical-superuser-only surface (ADR 0014); the shell dashboard module card points to `audit:list`.
- Route: `audit:list` → `/auditoria/` (English URL name, Spanish path), declaring `active_nav = "audit:list"`; highlighting is exact-match reflection of `active_nav`, no URL heuristics. There is no create/edit/delete route and no per-event detail page: an audit event is a single row and its detail is an inline expansion.
- Access gate: `audit.view`, via the shared `require_catalog_permission` decorator, on every request including HTMX. No new codename and no role gate, and nothing the screen links to widens access - a link to another module's detail is offered only when the actor also holds that module's view codename.
- Filters (all in the query string; any change resets to page 1; "Limpiar filtros" clears everything): date range on `created_at`, displayed in `America/Bogota`, defaulting to the current month with an explicit "Limpiar rango" for the whole history, and validating no future date and no reversed range with errors inline; actor (`user`); module derived from `entity_type` (`accounts.user`, `customers.client`, `products.product`, `pricing.pricelist` + `pricing.pricelistitem`, `sales.sale`); action built from the real `AuditLog.Action.choices` (23 actions plus a neutral option); an independent "solo eventos con cambio de valores" toggle (`field IS NOT NULL`); and a free search scoped to the entity identifier, the actor and the action/field vocabulary - never `old_value`/`new_value`, and with no new index or migration.
- The event taxonomy is `action` plus `field IS NULL`. There is deliberately no "semantic vs generic" category (the model cannot express it and one action writes both shapes) and no "Sistema/sin usuario" filter (no writer emits a null actor; a neutral label covers a historical one).
- List: a table with Fecha y hora, Usuario, Módulo, Evento, Registro afectado and Cambio. The affected entity is resolved in a batch per `entity_type` (one query per type, never one per row) through `django.apps.apps.get_model`, so `audit` does not hard-import the business apps; a row links to the target detail only when a compatible screen exists **and** the actor holds that module's view permission - and, for `accounts.user`, only for a General User, because the user module 404s for any other target. `pricing.pricelistitem` shows the related Product name unlinked; an unresolvable or deleted entity shows its UUID, and the row is never hidden. Action labels reuse `AuditLog.Action.choices`; a small presentation map translates the known field names and the structured patterns (`item.<product_id>.<attribute>`, `permission.<codename>`, `group.<name>`), falling back to the raw token and never rewriting a stored value. `old_value`/`new_value` render as escaped text, truncated with an inline expand/collapse; no secret is displayed (writers never store passwords, hashes, tokens or links).
- Numbered pagination at `AUDIT_LIST_PAGE_SIZE = 25` with stable order `-created_at, -id`, filter-preserving, and two distinct empty states (no history at all vs. filters produce no results). Filters and pagination work identically for full-page and HTMX requests. No export (no new permission, and `sales.export` is not reused).

### Shared confirmation component

- `templates/components/status_modal.html` is the single confirmation dialog for the whole system (Clients, Products and Price lists). It is operation-agnostic by construction: the file name is retained for continuity with ADR 0008, but the component owns only the dialog, the mechanics and the plumbing - never the operation. A second, equivalent modal is explicitly rejected.
- Structure belongs to the component, data belongs to the trigger. Any element marked with `data-confirm-open` opens the dialog and supplies its own contract through `data-*` attributes: `title` (heading), `entity` (the display name, shown emphasized), `body` (the consequence sentence, never repeating the entity name), `label` (confirm button), `cancel` (cancel button, default "Cancelar"), `url` (endpoint), `method` (default `POST`), `mode` (`htmx` or `form`), `target` (CSS selector swapped in `htmx` mode, default `this`), `tone` (`danger` for a destructive confirm, `primary` otherwise - the default is deliberately not destructive), `icon` (optional, `danger` or `info`, matched against a fixed in-component allowlist so a trigger can never inject markup; omitted by default, which is what the 11 state-change triggers rely on), and `initial-focus` (`confirm` by default, or `cancel`). Any number of `data-confirm-field-<name>` attributes become hidden POST fields named `<name>` (e.g. the Clients/Products `action` and `scope`).
- **The dialog is rendered exactly once, by the Application Shell**, and is no longer included per screen. `templates/base.html` includes it outside `#main-content`, because the shell's boosted `hx-select="#main-content"` navigation filters that element out of every response and would otherwise destroy a dialog mid-interaction. Two consequences follow. A screen must not include the component or pass a `show_status_modal`-style flag - what a permission gates is the **trigger**, not the dialog. And a per-screen test can no longer use a bare `"data-confirm-open" in html` to reason about that screen: the sidebar's sign-out trigger and the dialog's own script both make the substring true everywhere. Screen-scoped assertions use `tests.markup.confirm_trigger_count(markup)`, which counts real trigger elements inside `#main-content`; `page_body(markup)` scopes any other screen-scoped assertion for the same reason.
- One text set per trigger, not two variants switched by state: every state change re-renders the fragment carrying the trigger, so the entity partial is the single place where an entity's confirmation copy lives.
- Two submit modes, both inside that one dialog, chosen by data and never by a second component: (a) **HTMX** - a `hx-post` form with `hx-swap="outerHTML"`, `hx-select="unset"` and the trigger's target, closing the dialog on a successful (200) response; (b) **native form** - `method`/`action` bound from the trigger with `hx-boost="false"`, for operations that end in a full-page redirect (PRG), such as "Marcar como predeterminada" and the sign-out trigger.
- Cancel, the backdrop and Escape close the dialog **without sending a request**; `{% csrf_token %}` is present in both forms; `role="dialog"` + `aria-modal` + `aria-labelledby` + `aria-hidden`. Trigger copy is inserted as **text, never as markup** (`x-text`), so user-supplied entity names can never inject HTML. `hx-confirm` and `window.confirm` remain banned everywhere.
- **Focus is trapped and restored.** The dialog carries `x-trap.inert.noscroll`: Tab stays inside, the rest of the page is hidden from assistive technology, and the background stops scrolling. Both modifiers only set `aria-hidden` / `overflow`, so the backdrop click and the Escape key keep closing the dialog exactly as before. It also carries **`.noautofocus`**: without it the plugin's own `initialFocus` picks the first `[autofocus]` in DOM order, which is the hidden button of the *other* submit mode - precisely the sign-out case, where the form-mode buttons are the visible ones - and focus would land on an invisible control. The component therefore focuses the button itself, resolved from `initial-focus` **and** the active `mode`. This requires the `@alpinejs/focus` plugin, which the shell loads before the Alpine core (see below) and which the standalone login page omits, having no dialog to trap.
- **The double-submit guard is opt-in** (`data-confirm-guard-submit`, read with `hasAttribute` so it is never a `dataset.*` lookup). When present, the confirm button disables itself on the form's `submit` event - not on a button `click`, which would miss a repeated `Enter` pressed in a text field. Only the sign-out trigger opts in today; the 11 state-change triggers keep their behavior untouched.

### Client NIT and phone validation (FR-031, FR-032, BR-017)

- `phone` (Teléfono) and `contact_info` (información de contacto libre) are two distinct concepts. Only `phone` is validated as a phone number and normalized on storage; `contact_info` stays free text, is never treated as a telephone field, and is never normalized. No rename: the model already uses `phone` with the visible label "Teléfono".
- `nit` and `phone` are both optional (FR-008); when either is provided it must pass validation (BR-017). There is no "save with warning" mode - an invalid value rejects the save through the service.
- Single-source validators live in `apps/customers/validators.py`: `validate_nit` (official Colombian NIT verification-digit algorithm: normalize by removing dots, dashes and spaces; accept only digits; recompute the check digit with the official weight table), `normalize_nit`, and `validate_phone` / `normalize_phone` (wrap `phonenumbers`). Each validator has its own tests.
- NIT structural rule: the value is accepted when empty/whitespace-only (field is optional). Otherwise, after removing allowed separators it must be digits only; the last digit is the verification digit; the DV must match the official mod-11 algorithm. The base must have a length that lets the DV be computed with the weight table - a base longer than 15 digits has no computable DV with this algorithm and is rejected. The 15-digit ceiling is the structural limit of this algorithm (derived from the table's 15 weights), **not** a legal maximum length of the NIT; no further length rules are imposed.
- Phone rule: when provided, the value must be a valid Colombian number - accepted as national input (default region `CO`) or international input; parsed and validated with `phonenumbers`, including the region-code check rejecting valid numbers from other countries. The business requirement stays "Colombian phone", not a generic international validator.
- Phone persistence (E.164): the user is not required to type E.164; after parse + validation, the value is canonicalized to E.164 via `phonenumbers` (`normalize_phone`, e.g. `3001234567`, `300-123-4567` and `+57 300 123 4567` all store `+573001234567`). No manual transformation like `"+57" + value`; the canonicalization comes from the library's own formatter. No uniqueness constraint on `phone` in this change.
- Enforcement points are `create_client()` and `update_client()`: they invoke the validators, persist the normalized values (`nit` as digits, `phone` as E.164), and translate failures into domain exceptions with canonical Spanish messages (`InvalidNitError`, `InvalidPhoneError`, following the `DefaultPriceListNotFoundError` pattern). Forms cover presentation/input shape and reuse the same validator functions for immediate feedback, but are never the only barrier. Admin already delegates to the same services, so Admin and the custom UI enforce the same rule through the same code. The NIT algorithm is not reimplemented in Forms, Services or the Model - one implementation, in `validators.py`.
- NIT persistence: separators are stripped; only digits are stored (`900.123.456-8` → `9001234568`), with the verification digit as the last stored digit. The DV check is independent of any length rule for the base number.
- No uniqueness constraint on `nit` in this change: DV validation and uniqueness are different rules; a NIT-uniqueness decision (including how unfilled NITs would behave) is a separate business decision.

### Client location: Department/Municipality and the DIVIPOLA catalog (BR-018)

- `department` and `municipality` are optional but **not independent** (BR-018). A municipality without a department is rejected, not stored as-is: 67 municipality names in DIVIPOLA (`LA UNIÓN`, `ARMENIA`, `VILLANUEVA`, ...) belong to more than one department, so a bare municipality is ambiguous by construction. When both are given, the pair must exist in the catalog. A department alone must still exist. Both blank is valid.
- The single source of truth is the official dataset shipped at `apps/customers/data/divipola.csv` (Datos Abiertos Colombia / DNP): 1.122 records, 33 departments, UTF-8, no BOM. The file is **not** to be replaced, hand-edited or regenerated - it is the official data, and the CSV ships as-is. The file carries no source URL, publication date or version, so none is claimed in code or docs.
- `apps/customers/territories.py` reads the CSV **once, at import time**, into plain dictionaries. There is no database table, no migration, and no generated JSON artifact or second copy of the names to keep in sync. The loader asserts the invariants the rules rely on (record count, unique code, unique department/municipality pair) and raises at process start rather than validating against a catalog that lies.
- The module owns **facts and lookups only** (`normalize`, `municipalities_for`, `canonical_department`, `canonical_municipality`). The rule - what an invalid pair means - lives in `apps/customers/services.py` as `_resolved_location`, mirroring how `validators.py` holds the NIT/phone algorithms while the service owns the decision.
- Lookups are case- and accent-insensitive (`medellin` -> `MEDELLÍN`), but the **persisted value is always the catalog's own spelling**, so a Client row always matches DIVIPOLA instead of carrying a second spelling. Same intent as NIT/phone normalization (BR-017).
- Enforcement points are `create_client()` and `update_client()`, raising `InvalidLocationError` with a Spanish message and a `field` attribute (`"department"` or `"municipality"`) so every surface can attach the error inline without re-deciding which input is at fault. Django Admin already delegates to these services, so Admin enforces the identical rule through the identical code. The form stays shape-only.
- The `BOGOTÁ, D.C.` name is a department **and** the single municipality of that district; the comma is part of the name and must survive verbatim. It is the second-longest department name at 56 characters, comfortably inside the existing `max_length=100`, so no migration is needed.

**UI: cascading comboboxes, no API.**
- The create and edit screens (`/clientes/nuevo/`, `/clientes/<uuid>/editar/`) render `department` and `municipality` as two **cascading comboboxes** (`templates/components/territory_combobox.html`, driven by the shared Alpine state in `templates/customers/_client_form_fields.html`), not free text and not a native `<select>`: 33 departments and up to 125 municipalities per department, so the user needs to type to narrow the list.
- The in-memory catalog is serialized into the page with `json_script` and read by Alpine. There is **no request per keystroke and no external geography API**: the page ships the same names the server validates against.
- The browser filter mirrors `territories.normalize` (uppercase, accents stripped) so a typed `medellin` still finds `MEDELLÍN`. That duplication is presentation-only - it decides which suggestions appear, never whether a pair is valid, which stays in the service.
- The cascade prevents the invalid state rather than only reporting it: the municipality input is disabled until a department is entered, and choosing a different department clears a previously picked municipality. A rejected POST re-renders both typed values so the Administrator does not lose their work.
- The text inputs stay editable on purpose, so the screen degrades without JavaScript: a typed pair is still validated by the service rather than silently submitting an empty field.
- `templates/base.html` now declares `[x-cloak] { display: none !important; }`. Alpine hides `x-cloak` elements when it boots, but nothing hid them before that, so the two existing components using it (the shared modal, the password field) and the new dropdowns were all painting for one frame. Alpine's docs require the rule and the CDN Tailwind build has no equivalent utility.

**Dependency: `phonenumbers` (new).**
- Problem it solves: validating that a provided phone is a reachable Colombian number requires the current national numbering plan. Colombia's plan changes over time (fixed lines moved to 10-digit national dialing in 2021); a hand-written regex on today's format is born stale and would not catch the next regulatory change.
- Alternatives considered: (a) hand-rolled regex / manual format checks - rejected because they hard-code the current plan and offer no defense against future renumbering; (b) `django-phonenumber-field` - rejected because it couples validation to a model field type, and we do not want to change `Client.phone`'s field type for a pure validation concern.
- Reason for choosing: `phonenumbers` is the Python port of Google's `libphonenumber` - kept up to date against official numbering data, pure Python, no framework coupling. Tracking regulator changes means upgrading the library, not migrating rows or rewriting rules.
- Impact: one runtime dependency; `Client.phone` remains a `CharField` (no field type change, no schema migration for validation).

### User and permissions model

- Custom User model extending `AbstractUser` with `email` as `USERNAME_FIELD`
- `first_name` and `last_name` are mandatory for Users who can register sales (Vendors)
- Django Groups represent roles: "Administrador" and "Usuario general"
- Django's native Permission model with custom codenames defined declaratively in code
- Effective permissions = (Group permissions union direct grants) minus explicit revokes; a revoke always beats a grant, even a direct one
- Individual permissions can both grant and revoke inherited permissions
- The declarative catalog (28 codenames) lives in `apps/accounts/permission_catalog.py` (pure data) and is seeded into Django Permissions plus the two role Groups by migrations `accounts.0003` and `accounts.0006` through `sync_permission_catalog()` (idempotent and bidirectional; it reconciles each declared Group to its exact `GROUP_PERMISSIONS` composition, never touching direct grants or overrides). Migration `accounts.0006` also remaps the pre-split catalog (legacy `sales.view`/`update`/`cancel` and `*_delete` codenames) onto the new split/renamed codenames for groups, direct grants and `UserPermissionOverride` rows before pruning the legacy rows.
- `UserPermissionOverride` rows record explicit revokes; an explicit grant clears the standing override; `restore` removes both
- Effective resolution at runtime lives in `apps/accounts/permissions.py`: `has_permission(user, codename)` and `get_effective_permissions(user)` (superusers always hold the full catalog)
- Permission management is a custom screen (`accounts:user_permissions` at `usuarios/<uuid:pk>/permisos/`) reached from the custom User detail and gated by the `users.permissions` catalog permission. It renders exactly the six `Usuario general` baseline permissions as per-row revoke/restore toggles (no `grant` action, no global Save); with the HTMX header it answers the affected row fragment, otherwise it PRG-redirects. Each real change emits one `PERMISSION_CHANGED` AuditLog row with the before/after state
- `is_active` controls access; deactivation does not invalidate existing sessions
- Django Admin is reachable only by the technical superuser (`is_active` and `is_superuser`); the business roles use only the shell surfaces (ADR 0014). The target `is_staff` state is `True` for the superuser and `False` for `Administrador`, `Usuario general` and no-role accounts
- No UserProfile model unless a future requirement justifies it

### Permission catalog (MVP)

```
sales.create, sales.view_own, sales.update_own, sales.cancel_own
sales.view_all, sales.update_all, sales.cancel_all, sales.export
customers.view, customers.create, customers.update, customers.deactivate
products.view, products.create, products.update, products.deactivate
price_lists.view, price_lists.create, price_lists.update,
price_lists.manage_items, price_lists.deactivate, price_lists.set_default
users.view, users.create, users.update, users.deactivate, users.permissions
audit.view
```

Sale permissions are split by scope: `*_own` (a Vendor's own Sales, BR-007) belong to `Usuario general`, `*_all` (every Sale, FR-021) to `Administrador`, and `sales.create` is Vendor-only. Administrador group (24): every catalog codename **except** `sales.create` and the three `sales.*_own`. Usuario general group (6): `sales.create`, `sales.view_own`, `sales.update_own`, `sales.cancel_own`, `customers.view`, `products.view` (deliberately without `sales.export`).

### Data model

- All entities use UUID7 as primary key (confirmed in FR-026)
- Optional `code` field on Client, Product, PriceList — free text, no validation in MVP
- **Client: always has exactly one PriceList (never null); deactivation preserves history. Name structure (Opción C): `business_name` (nombre comercial, obligatorio), `first_name` (primer nombre, obligatorio), `second_name` (segundo nombre, opcional), `first_last_name` (primer apellido, obligatorio), `second_last_name` (segundo apellido, opcional). Properties: `full_name` (concatenación de los 4 componentes), `display_name` (business_name o fallback a full_name).**
- Product: active/inactive, optional photo via `ImageField` + `default_storage`; deactivation preserves history
- PriceList: one marked as default (fallback); assigned to one or more Clients; active/inactive via logical deactivation
- PriceList lifecycle: the default PriceList is untouchable (never deactivated or deleted; only explicit promotion through `set_default_pricelist` replaces it); a PriceList assigned to Clients cannot be deactivated (no automatic reassignment, the operator reassigns explicitly); there is no hard delete - deactivation preserves the row, UUID, items, and history
- PriceList active quota: at most 5 active PriceLists at once (the default counts); enforced in services under a transaction-scoped `pg_advisory_xact_lock`, guaranteeing the ceiling even under concurrent create/reactivate
- PriceListItem: explicit model (price_list, product, price) with unique constraint on (price_list, product); no M2M direct
- Sale: states `active` → `modified` | `cancelled`; no draft state; created as `active` immediately. All money is integer COP (`total`); `version` starts at 1 and increments on every accepted modification (optimistic concurrency, BR-025); `idempotency_key` is nullable and unique (BR-020); `payment_method` is `cash` for the whole MVP.
- Sale: frozen historical data (FR-033 / BR-019, ADR 0010) - `client_business_name`, `client_full_name`, `client_nit`, `client_address`, `client_department`, `client_municipality`, `client_phone`, `vendor_full_name`. No `contact_info`, no PriceList snapshot.
- SaleItem: product, quantity (1..999, BR-022), `unit_price` and `subtotal` as integer COP, both frozen at sale creation, plus the frozen `product_name` / `product_code` (FR-033). Removal is allowed while at least one line remains (BR-024).
- Receipt: rendered at read time from the frozen values (no `html_content` column, no template engine inside the sale transaction, ADR 0010); sequential number YYYY-NNNNN, generated atomically in same transaction as Sale
- ReceiptSequence: table with (year, last_number), SELECT FOR UPDATE for concurrency safety
- AuditLog: independent model, immutable, one record per modified field; supports semantic actions

### Pricing (monetary representation)

- Prices are expressed in Colombian pesos (COP) as **whole integers only** — no decimals or cents (e.g. 1250, never 1250.50). This matches the COD/Cash-and-carry nature of the business and avoids floating-point errors (BR-011).
- `PriceListItem.price` is a `PositiveIntegerField`; a value with non-zero cents (from any source, including decimal strings) is **rejected**, never rounded or truncated (BR-011).
- The admin inline form and the `add_pricelist_item` service reject non-integer values uniformly; both also enforce the minimum of 50 COP (`MIN_PRICE`), backed by a DB `CheckConstraint` (BR-012).
- The minimum unit for any reference to money is the peso; future `resolve_price`/sale totals operate directly on integers without precision loss.

### Sale lifecycle

- No drafts; sale created as `active` immediately upon vendor confirmation
- Modifications are unlimited in count and have no time limit (BR-008)
- Only currently active Products can be added when modifying; inactive Products already in the Sale remain visible. An inactive Product already in the Sale can still be reduced or removed, never re-added.
- The Client is immutable on a modification; existing line prices stay frozen and only new lines are priced at the current price (BR-024)
- Concurrent modifications are rejected rather than silently merged: `modify_sale(..., expected_version=...)` compares against the row locked `SELECT ... FOR UPDATE`, and only an actually-different target state increments `version` (BR-025)
- Cancelled Sales appear as read-only in vendor's "My Sales" list; cancellation is irreversible in the MVP and reaches no modification action
- Cancellation requires a closed-list reason (`error_al_registrar`, `venta_duplicada`, `cliente_rechazo`, `otro`), with `cancel_notes` mandatory for `otro` (BR-023), on its own mobile-first screen driven by `templates/components/status_modal.html` (no `hx-confirm`, no `window.confirm`)
- Client is re-validated at confirmation time; deactivation between selection and confirmation blocks the sale
- Deactivated vendor can complete an in-progress sale; subsequent login is blocked

### Sale registration idempotency

- The in-progress cart lives in the session (`SESSION_CART_KEY = "sale_cart"`); there is no draft entity and no browser-side persistence
- `Sale.idempotency_key` is nullable + unique. The key is minted when the cart is persisted (not at confirmation time), reused across retries of the same confirmation, and dropped when the cart is cleared (BR-020)
- A retry - double tap, refresh, flaky connection - returns the already-created Sale instead of creating a second one and consuming a second receipt number
- The replay lookup is strictly scoped to the original actor, including for an Administrator: a key is never a way to read someone else's Sale
- Changing the selected Client mints a new key; the old one is discarded, because the two carts are different sales
- The race is resolved with a nested `transaction.atomic()` savepoint: on `IntegrityError` the transaction is rolled back only to the savepoint, and the winning Sale is then read

### Vendor New Sale experience (Nueva venta)

- **Presentation only; no domain rewrite.** The experience polishes the existing continuous workspace (choose client -> build cart -> review -> confirm -> receipt) on top of the existing sales services; `register_sale`, `resolve_price`/`resolve_price_or_none`, `sale_cart_summary_for` and `listing_for_client` keep their contracts. No schema changes, no migrations: all new state is session-level or display-level (ADR 0015).
- **Cart ownership (US 61-64).** The session cart records the owning user id (`owner_id`); every cart-modifying or confirming view verifies it before acting. On mismatch: no write, the cart is dropped, and a comprehensible message is shown without echoing the other user's client, products or amounts. The session mechanism and the idempotency key are untouched.
- **Expanded client search (US 1-11).** Token-AND over case-insensitive substring matches across business name, the owner's name fields, `code`, `address` and `municipality`, restricted to active Clients and resolved in the database. `nit`, `phone`, `department` and `contact_info` are deliberately not search fields.
- **Recent clients (US 12-20, FR-034).** Up to 5 distinct active Clients with the Vendor's own non-cancelled Sales, ordered by the most recent such Sale, shown only while the search box is empty and selected through the same flow as a search result.
- **Hybrid quantity editing (US 23-29).** A catalog tap adds one unit (`delta=1`); the cart offers `-`/`+` controls plus direct numeric entry (`inputmode="numeric"`), with no per-line Update button. Bounds 1..999. Each line carries a monotonic edit sequence so rapid or out-of-order requests settle on the last quantity requested.
- **Money format (US 76-77).** One presentation format, `$ 1.250`, applied through the `money` template filter to catalog, cart, line prices, subtotals, total, receipt and My Sales; stored amounts and totals remain exact integers.
- **Price re-validation and reconfirmation (US 39-47, BR-026).** The cart carries an *accepted price* per product (the last price shown); the confirmation compares it against the domain's *current price* server-side, without advancing the reference first and without ever trusting amounts from the browser. On a difference the Sale is not registered and the workspace re-renders with previous -> new per line plus the updated total; one explicit action adopts the current prices and registers in the same request, reusing the same idempotency key. Only a clean cart render and that explicit accept advance the reference; reconfirmation never bypasses the client-active and product-availability checks.
- **Uncertain-outcome recovery (US 53-56).** On success the session stores a recovery marker with the created Sale id, written in the same session write that retires the cart. A confirmation POST that finds an empty cart and a marker redirects to that Sale's receipt with an informational message - never a false failure. The marker is not consumed by a recovery, is only honoured for a Sale owned by the Vendor in session, and is retired by either of two acts, both of them decisions about the next registration: the receipt's "Nueva venta" action and the birth of the next cart when a client is selected (opening or reloading the registration screen is navigation, not a decision, and keeps it alive).
- **Double-submit guard (US 57-59, UX only).** The confirm control disables itself while a request is in flight and releases when the request did not end in a navigation. The duplicate-prevention guarantee remains the service's idempotency.
- **Receipt actions (US 65-71).** The created page is the success state and ends the flow with "Nueva venta" (a POST - it retires the recovery reference and clears any cart), "Imprimir" (the browser's print dialog over the existing `@media print` styles, with buttons and navigation excluded from paper) and a link to Mis ventas.
- **Access.** The whole flow stays gated by the catalog permission `sales.create` through the shared catalog-permission decorator; no new codename, no role change.

### Receipt generation

- Generated in the same database transaction that creates the Sale
- Receipt number (YYYY-NNNNN) generated via `ReceiptSequence` table with `SELECT ... FOR UPDATE`
- Numbers are never reused, even if the Sale is later cancelled
- Receipt is HTML rendered via Django Template, optimized for screen and print (`@media print`)
- Receipt accessible via URL; fields: receipt number, date/time, Client info, Vendor name, line items, total
- No fiscal data, no QR, no PDF in MVP
- Receipt generation decoupled from business logic to allow future PDF addition

### Audit system

- `AuditLog` model: user, timestamp, action, entity_type, entity_id (UUID), field (nullable), old_value (nullable), new_value (nullable)
- One record per modified field on UPDATE; CREATE and DELETE generate single records with appropriate nulls
- Semantic actions supported: `SALE_REGISTERED`, `SALE_MODIFIED`, `SALE_CANCELLED`, `PRICE_CHANGED`, `PRICE_LIST_CREATED`, `PRICE_LIST_UPDATED`, `PRICE_LIST_DEFAULT_CHANGED`, `PRICE_LIST_DEACTIVATED`, `PRICE_LIST_ACTIVATED`, `USER_CREATED`, `USER_UPDATED`, `USER_DEACTIVATED`, `USER_ACTIVATED`, `PERMISSION_CHANGED`, `CLIENT_CREATED`, `CLIENT_UPDATED`, `CLIENT_DEACTIVATED`, `CLIENT_ACTIVATED`, `CLIENT_PRICELIST_CHANGED`, `PRODUCT_CREATED`, `PRODUCT_UPDATED`, `PRODUCT_DEACTIVATED`, `PRODUCT_ACTIVATED` (the complete catalog lives in `apps/audit/models.py` and is pinned by the `test_catalog_should_equal_canonical_spec_set` test in `apps/audit/tests/test_models.py`)
- Implementation: emission lives exclusively in the domain `services.py` functions, always inside the same `transaction.atomic()` block as the business write (a failed audit write rolls back the operation). No Django signals are used anywhere - do not introduce them
- Domain services take an `actor: User | None = None` keyword argument; the acting user is recorded in `AuditLog.user`, and the affected object (client, product, user, sale, price list/item) is the `entity`
- Value serialization is deterministic: booleans as `"true"`/`"false"`, UUIDs lowercase, `Decimal` as two decimals, datetimes/`date`/`time` ISO 8601, model instances as their string pk, `None` as null. Null on `old_value`/`new_value` means "no such value" (e.g. a newly-set field), distinct from `""` and the literal strings `"false"`/`"active"` etc.
- Immutable from application layer: no user-facing edit or delete; the model, its default manager/queryset, and the read-only Django Admin enforce write-once (ADR 0002)

### Price resolution

- For a given Product and Client: check Client's PriceList first; if no PriceListItem exists, check the default PriceList; if neither has it, the Product is not available for that Client
- Resolution happens at sale creation/modification time; resolved prices are frozen in SaleItems
- Vendor sees only the resolved price, not the full price list structure

### Dashboard

- One post-login URL for every business-role User (`/panel/`, `accounts:dashboard`); the page is a role-aware hub: Administrator (`Administrador` Group member) vs. Vendor Workspace (`accounts/workspace.html`). The technical superuser is dispatched to `/admin/` and does not use this hub (ADR 0014).
- Dashboard content: sale count (current month), total sales amount (current month), active Client count, active Product count, and links to the six admin modules
- Metrics aggregate across `sales`/`customers`/`products` in `apps/reports/services.py`: `dashboard_sections(user, period)` is the single composition point - it reads the viewer's effective permissions once and only then invokes the section aggregations (`sales_section`, `clients_section`, `products_section`) the viewer holds - rendered by `accounts`' `DashboardView` into `reports/dashboard.html`
- Module grid and workspace actions are permission-driven (`apps/accounts/navigation.py`: `OPERATIONAL_NAV` + `ADMIN_MODULE_NAV`, resolved via `nav_items_for`); the dashboard itself is role-gated so a Vendor with one extra permission never sees aggregate metrics
- Current month is resolved in local time (`America/Bogota`), all Sale statuses included (matches the admin sale list default)
- No auto-refresh via HTMX in MVP; designed for future metric additions

#### Dashboard scope extension decisions (approved 2026-10)

Ampliación de alcance fechada: los gráficos y rankings no formaban parte del MVP original (ver "Out of Scope"); las decisiones siguientes los añaden sin reescribir la decisión histórica.

- **Period selector:** `?periodo=hoy|7dias|mes`, default `mes`, validated server-side against a closed list; absent, empty or unknown values fall back to `mes` with a 200 (a stale link never breaks). The period drives only the sales figures (count, importe, average, comparison, trend, rankings); active Client/Product counts stay instantaneous. All intervals are semi-open (`created_at >= start`, `created_at < end`) resolved in `America/Bogota` (`timezone.localtime`/`localdate`, never `date.today`).
  - `hoy`: `[today 00:00, tomorrow 00:00)`; previous = the whole previous calendar day.
  - `7dias`: `[today-6 00:00, tomorrow 00:00)`; previous = the 7 calendar days immediately before.
  - `mes`: current = `[1st 00:00, next-month 1st 00:00)` (the original rule above, unchanged); previous = `[prev-month-1st 00:00, prev-month-1st + N days 00:00)` with `N = min(day-of-month, days-in-previous-month)` - a month-to-date window is never compared against a full previous month (day 31 vs a 30-day month compares days 1-30).
- **Comparison:** absolute delta always computed; percentage delta renders `—` when the previous period is 0 (never infinity, never a division by zero); an empty period renders `0`, never blank. Percentages show one decimal with a comma and an explicit sign.
- **Average:** `importe / count` over the same window and status set; `—` when count is 0; rounding is display-only and never persisted. Label: "Valor promedio por venta registrada (incluye anuladas)".
- **Status semantics (unchanged, `spec-mvp` Dashboard decision above):** every sales figure - count, importe, average, trend, rankings - includes `active`, `modified` and `cancelled`, matching the admin sale list default. Labels must never imply net income or money actually collected; a net-of-cancellations indicator, if ever wanted, is a new metric with its own name and permission, never a silent redefinition.
- **Trend:** daily buckets of `SUM(Sale.total)` in `America/Bogota`, only for `7dias` (7 buckets) and `mes` (day 1..today); no chart for `hoy` (the numeric comparison covers it). Zero-sales days render a zero bar; an all-zero period renders the empty state instead of the chart. Server-generated inline SVG with `role="img"` + `aria-label` and an equivalent data table in the DOM. No charting library, no client-side JS; if SVG turns out disproportionately complex during implementation, a simpler alternative is proposed before adding any dependency.
- **Rankings (top 5):** vendors ordered by importe descending, tie -> name ascending, each row linking to `sales:admin_sales_list` with `vendor`, `date_from`, `date_to` built from the window (`date_to = min(end-exclusive - 1 day, today)`), and **no link when the vendor is inactive** (the filter only accepts active users; a bad link would silently render the list unfiltered). Products ordered by units descending, tie -> importe descending then name ascending, showing units and importe; no product sales-filter link is invented (none exists); rows link to the catalog only with `products.view`.
- **Authorization:** hub access remains a role decision, and the sidebar "Dashboard" entry follows the role (not `sales.view_all`); section content follows effective permissions - sales count/importe/average/comparison/trend/vendor ranking/product ranking: `sales.view_all`; active Clients: `customers.view`; active Products: `products.view` (also gates the product catalog link); module cards: their existing per-item codenames. Unauthorized sections are never computed (providers not invoked) nor rendered; authorized-but-empty sections render their empty state. No new codename, no group-name checks.
- **Performance:** single synchronous render in one request; no per-widget HTMX, no auto-refresh, no refresh button, **no cache** (no `CACHES`, no dependencies). Query budget: metric queries <= 7 and independent of row volume; full GET target <= 12 queries, measured at implementation with the house `CaptureQueriesContext` pattern and the measured figure recorded here; if the figure exceeds the target because of pre-existing navigation queries, the number is documented and an explicit optimization is proposed - never a silently lowered budget. Re-evaluation triggers for any future cache: measured budget overrun after `EXPLAIN`-backed query tuning, ~10^4 Sale rows, or a multiple-visits-per-minute usage pattern; any cache must be computed after authorization with permission/period-aware keys.
- **Rendering:** money through the `money` filter (`$ 1.250`), replacing `|floatformat:0` on this screen; unexpected errors propagate (no silent partial rendering - with a single render there is no partial-failure state by design).

## Testing Decisions

- Test framework: pytest + pytest-django + factory-boy + httpx
- Three test tiers defined in pyproject.toml: `unit` (no real DB, factories/mocks), `integration` (real PostgreSQL via Docker), `e2e` (full user flows via views/HTMX)
- Tests should verify external behavior (HTTP responses, database state, permission enforcement) not implementation details
- Key test seams:
  - **Price resolution service**: given a Client with PriceList and a Product, verify correct price is returned (Client list → default list → unavailable)
  - **Sale creation service**: given Vendor, Client, and SaleItems, verify atomic creation with Receipt generation and ReceiptSequence increment
  - **Sale modification service**: given an existing Sale, verify only active Products can be added, inactive Products in history remain, status transitions correctly
- **Permission enforcement**: verify Vendor cannot access admin-only views, cannot modify other Vendors' Sales
- **AuditLog generation**: verify correct records are created for each auditable operation
- **Receipt number concurrency**: verify concurrent sale creation produces unique, sequential receipt numbers
- **PriceList lifecycle service**: default untouchable, client-assigned block, idempotent deactivate/activate, and the 5-active quota on create/reactivate (including a concurrent-creation race that must allow exactly one winner)
- **Client PriceList reassignment service (`assign_client_pricelist`)**: valid reassignment to active list, rejects inactive target, idempotent on same list, allows inactive client, allows default as target, does not affect historical sales
- **Client name structure (Opción C)**: create with all 5 name fields, validation of required fields (business_name, first_name, first_last_name), whitespace stripping, display_name and full_name properties
- **Audit query screen (ADR 0012)**: HTTP-seam coverage for the filters (date range default/clear/invalid, actor, each module including the `pricing.pricelistitem` fold, action, the independent field-presence toggle, search scoped away from values), `audit.view` gating on both GET and HTMX, batch entity resolution without N+1, permission-aware links (including `accounts.user` only for a General User), label mapping and fallback, and the two empty states
- **Self-service profile screen (ADR 0013)**: HTTP-seam coverage for access with no catalog permission, identity edits (inline errors, PRG and success message, no-op), the password card (current password required, confirmation, `form` discriminator 400, current session preserved and others invalidated, no secret repopulated after an error), per-changed-field audit rows, and the static navigation entry present in both shells and absent from `sidebar_groups_for`; a service seam for `update_own_profile` and `account_role`; no regression to login, logout, reset or activation
- **Django Admin and technical-superuser boundary (ADR 0014)**: Admin access verified through both the login form (a staff non-superuser is rejected) and direct internal Admin pages (non-superuser denied); the business-route middleware method matrix (`GET`/`HEAD` → 302 to `/admin/`; `POST`/`PUT`/`PATCH`/`DELETE` → 403; `OPTIONS` → 403, never redirected) asserting the view is not executed and no data changes; login dispatch destination per account type; the exemption set (admin namespace, the six auth endpoints, static, media in `DEBUG`) with a route-coverage test that reflects the real URL surface and asserts the declared exemptions equal the runtime-allowed set; preserved defense-in-depth tests for `UserAdmin` privileged-field hiding and read-only `AuditLogAdmin`; and the existing catalog-permission tests for `Administrador` and `Usuario general` on their own shell surfaces
- **Dashboard scope extension (2026-10)**: metric formulas per period (including the day-31 vs 30-day previous-month cut, the `hoy`/`7dias` boundaries and `America/Bogota` day resolution), all-status inclusion per sales figure, zero/empty/`—` semantics (previous period 0, average with no sales), safe period fallback to `mes` with 200, per-section permission gating with unauthorized providers asserted not invoked, the role-vs-permission split (sidebar "Dashboard" entry role-decided), ranking ordering/ties/top-5 limit and the inactive-vendor no-link rule, deep-link date bounds, SVG accessibility (`role="img"`, label, equivalent table) and absence of chart JS, query budget with counts that do not grow as `Sale` rows grow, and the six module cards returning 200 for the business Administrator
- **Vendor New Sale experience (ADR 0015)**: the primary seam is the Vendor sales view family exercised through the Django test client with session and HTMX semantics (client search, recents, select client, product listing, add/remove/quantity, confirm, created); asserted coverage includes cart ownership, price re-validation (a differing confirm registers nothing and shows the diff; explicit reconfirmation registers reusing the idempotency key; a diff render does not advance the accepted reference), uncertain-outcome recovery (retry recovers the same receipt, the marker survives retries, "Nueva venta" retires it, another user's sale is unreachable), quantities in 1..999, the `$ 1.250` format across surfaces, and the receipt's closing actions; plus one integrated end-to-end journey (`tests/test_vendor_new_sale_flow.py`, `e2e` marker) walking the whole flow in one continuous session and re-asserting the crossing invariants (atomic Sale + Receipt, sequential unique numbering, frozen snapshots, permissions, ownership, availability)
- Prior art: project already configured with pytest markers (`unit`, `integration`, `e2e`) and factory-boy dependency

## Out of Scope

- Django REST Framework (added later if mobile app or API needed)
- PDF generation for Receipts (WeasyPrint or similar)
- Draft state for Sales
- Time limit for modifying/cancelling Sales
- Multi-tenancy
- Offline mode or sync
- Electronic invoicing (DIAN)
- Inventory/stock management
- Payment gateway integration
- Product categories or hierarchical variants
- Product codes with prefix format (field exists but no validation)
- Automated email/WhatsApp receipt sending
- ~~Dashboards with charts or advanced analytics~~ - **partially reversed by a dated scope extension (approved 2026-10)**: a server-generated SVG trend, period comparison and top-5 rankings are now part of the dashboard scope (see "Dashboard del administrador" → "Dashboard scope extension" above). Charting libraries, client-side chart JavaScript, custom date ranges, auto-refresh and advanced analytics remain out of scope
- ~~Profile editing by users themselves~~ - **reversed by ADR 0013** (now in the MVP, see "Self-service profile ('Mi perfil')" below). The companion restriction stands: **no `UserProfile` model** is created - the identity fields already live on the custom `User` (ADR 0001).
- Session invalidation on user deactivation
- Renaming or relocating `/admin/` as an access-control measure (ADR 0014 keeps the path and the `admin` namespace; renaming is not access control)
- Automatic deactivation or regrouping of existing accounts whose purpose is unconfirmed (ADR 0014; a test-like account's purpose remains an open item until the business decides)
- Backup policy (recommended in NFR but not implemented by the system)

## Further Notes

- The PRD is at `docs/PRD.md` and should be treated as the source of business requirements
- The domain glossary is at `CONTEXT.md` and should be used for all code naming
- ADRs are at `docs/adr/` (ADR 0001-0015) and document the architectural decisions
- The project uses `uv` for dependency management, `ruff` for linting/formatting, `mypy` with django-stubs for type checking
- PostgreSQL is required (not SQLite) for `SELECT ... FOR UPDATE` and UUID7 support
- The `code` field on Client, Product, and PriceList is optional and unvalidated in MVP; its format is a pending business decision
- The email provider for password recovery is a pending infrastructure decision
- Before activating the Client `nit`/`phone` validations (FR-031, FR-032, BR-017) on an installation that already holds real Clients, an audit of existing data must be run and invalid records corrected. As of this scope the system is pre-first-deploy, so no audit command is built now. For existing Clients with an unrecoverable invalid `nit`, the policy is to clear the field (it is optional) rather than keep incorrect data.
- Deployment infrastructure and budget are pending business decisions
