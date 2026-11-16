# UI Spec: Dashboard de Administrador (`/panel/`)

Status: implemented and verified against code and tests (2026-10). This is the
UI specification of the Administrator dashboard **as actually built**, under the
dated scope extension approved by the product owner in 2026-10 (see
`docs/spec-mvp.md` -> "Dashboard del administrador" -> "Dashboard scope
extension", and `docs/PRD.md` -> "Alcance" for the dated amendment). It does
not rewrite the original MVP dashboard (four month-scoped metrics, no charts -
stories 63-64 of `docs/spec-mvp.md`), which remains the historical baseline.

No ADR governs this screen: the extension was approved as easy-to-reverse and
not surprising out of context, so it is recorded as a dated scope extension
rather than an architectural decision.

## Route, view and rendering

- URL: `/panel/` (`accounts:dashboard`), rendered by `DashboardView`
  (`apps/accounts/views.py`) into `templates/reports/dashboard.html`, inside
  the Application Shell (ADR 0006). Page title: "Panel de administración".
- The page is a **role-aware hub**: an active member of the `Administrador`
  group gets this Dashboard; everyone else gets the Vendor workspace
  (`accounts/workspace.html`; its own specification is
  `docs/ui-specs/vendor-home.md`). The technical superuser never reaches it -
  the business-route middleware redirects `/panel/` to `/admin/` (ADR 0014).
- Opening the hub is a **role decision**; the data inside it follows
  **effective permissions** (see "Section authorization"). The sidebar
  "Dashboard" entry is role-gated (`NavItem.codename = None`) and survives any
  permission revoke (dashboard extension US 13).
- Rendering is **one synchronous GET**: no HTMX of its own (the period chips
  are plain links), no auto-refresh, no per-widget requests, no refresh
  button, no cache.

## Period selector

- Closed list carried by `?periodo=`, one definition in
  `apps/reports/services.py::PERIOD_CHOICES`:
  | Slug | Label |
  |---|---|
  | `hoy` | Hoy |
  | `7dias` | Últimos 7 días |
  | `mes` | Este mes (default) |
- Absent, empty or unknown values fall back to `mes` and answer `200`: a stale
  or hand-edited link never breaks the page (US 19).
- The active period is a `<span aria-current="true">`; the other two are plain
  GET links, so the selection survives reload, back button and a shared URL
  (US 17-18).
- The selector renders **inside the sales section**: without
  `sales.view_all` there are no sales figures to move, so the chips would be
  dead markup (US 58).
- All window bounds resolve in the **business time zone** - the active Django
  time zone, declared once as `TIME_ZONE = "America/Bogota"` in
  `config/settings/base.py`. The implementation uses Django's local-time
  helpers only (`timezone.localdate`, `timezone.make_aware`,
  `TruncDate(tzinfo=timezone.get_current_timezone())`), never `date.today()`
  nor a hard-coded zone; no `LocaleMiddleware` is installed, so the active
  zone is always the settings default. Every interval is half-open
  (`created_at >= start`, `created_at < end`) so adjacent windows touch
  without sharing a Sale (US 21).
  This is a deliberate contract, not an accident of configuration: the same
  active-zone idiom is used by the whole application (audit date filters,
  sales export, sales-list date widget), so one declaration is the single
  source of truth, and the suite pins it - `test_dashboard_periods.py`
  asserts the window bounds are aware `America/Bogota` midnights, so a
  `TIME_ZONE` drift fails the tests instead of passing silently.
  **Residual risk:** introducing `LocaleMiddleware` or any per-request
  `timezone.activate` (e.g. a future per-user time-zone preference) would
  silently move every window and every daily bucket here, plus the audit
  filters and the export; that contract must be revisited together with
  those surfaces before such a change lands (see `AGENTS.md` section 21).

| Period | Current window | Equivalent previous window |
|---|---|---|
| `hoy` | `[today 00:00, tomorrow 00:00)` | the whole previous calendar day |
| `7dias` | `[today-6 00:00, tomorrow 00:00)` | the 7 days immediately before (`[today-13, today-6)`) |
| `mes` | `[1st 00:00, next-month-1st 00:00)` | `[prev-month-1st, prev-month-1st + N)` with `N = min(today.day, days in previous month)` - a month in progress never compares against a complete previous month (day 31 vs a 30-day month compares days 1-30) |

- The period drives **only the sales figures** (cards, comparison, average,
  trend, rankings); "Clientes activos" and "Productos activos" are
  instantaneous counts, independent of the window (US 20).

## Status semantics and money (honesty rules)

- Every sales figure - count, amount, average, trend and both rankings -
  includes **all lifecycle statuses** (`active`, `modified`, `cancelled`),
  matching the Administrator sale list default (US 24, 51).
- No label may suggest net income or money actually collected: the cards say
  "registradas (incluye anuladas)" everywhere. A net-of-cancellations metric,
  if ever wanted, is a new metric with its own name and permission.
- Every amount uses the application's `money` filter
  (`apps/sales/templatetags/money.py`): `$ 1.250`; a negative delta renders
  `-$ 750`. Integers end to end - no `floatformat` on this screen (US 30).
- An empty window renders `0` / `$ 0`, never blank (US 25); "no value" renders
  `—`, never a fabricated zero (US 27).

## Sections

### Sales cards

Three cards in one grid (2 columns on mobile, 3 on desktop), each with a
visible label defining it (US 31):

1. **Importe de ventas registradas (incluye anuladas)** - `SUM(Sale.total)`
   over the window, via `money` filter.
2. **Ventas registradas (incluye anuladas)** - `COUNT(Sale)` over the window.
3. **Valor promedio por venta registrada (incluye anuladas)** - amount divided
   by count, rounded half-up to whole pesos for display only (never
   persisted); `—` when the window holds no Sales (US 26-27).

Each sales figure carries its movement against the equivalent previous window
(computed inside the same aggregation, so it can never drift onto another
window or status set):

- **Absolute delta always**: `+$ 1.250 · +33,3 %` for amounts (money filter,
  explicit `+` when positive), `+3 · +33,3 %` for counts.
- **Percentage with explicit sign, one decimal, comma separator**; renders
  `—` when the previous window is zero - never infinity, never a division by
  zero (US 35-36).
- One visible note under the grid: "Variación vs. período anterior
  equivalente" (US 37).
- Variations are text, never colour or icons alone (US 61).

### Daily trend ("Tendencia")

- Own aggregation `trend_section` (daily `SUM(Sale.total)` buckets); shares
  the sales window, status set and permission (`sales.view_all`) with the
  cards (US 38, 51).
- Rendered only for multi-day windows: `7dias` (7 buckets) and `mes` (day
  1..today). **No chart for `hoy`**, and none on the first day of a month when
  `mes` still holds a single day - a single point is not a trend (US 39).
- Buckets resolve per **local day** (a Sale at 00:30 local lands on the local
  date); a day without Sales is an explicit zero bucket, never a gap (US 40).
- An all-zero window renders the empty state instead of a flat chart:
  "No hay ventas registradas en este período, así que no hay tendencia que
  mostrar." (US 41).
- **Server-drawn inline SVG**, no charting library and no client-side JS (US
  42). Geometry in `apps/reports/templatetags/trend.py::trend_bars`: viewBox
  `0 0 700 140`, one column per day, bar width = 70 % of the column, bar
  height proportional to the window's peak day with a 1-unit minimum for any
  nonzero day, a full-height grey track per column and a baseline line.
- Accessibility (US 43): `role="img"`, `aria-label="Tendencia diaria del
  importe de ventas registradas (incluye anuladas)"`, `aria-describedby`
  pointing at a visible sentence, and the equivalent data table ("Día" /
  "Importe de ventas registradas") in the DOM behind a native `<details>`
  ("Ver los valores por día").
- Heading: "Importe diario de ventas registradas (incluye anuladas)" - the
  same honesty standard as the cards (US 44).

### Vendor ranking (top 5)

- Own aggregation `vendor_ranking_section`: vendors (any account that
  registered Sales in the window, Administrator included) ordered by amount
  descending, tie-break name ascending, then `pk`; at most
  `RANKING_LIMIT = 5` rows (US 45).
- Each row links to the Administrator sales list already filtered by that
  vendor and by the window on screen:
  `sales:admin_sales_list?vendor=<uuid>&date_from=<YYYY-MM-DD>&date_to=<YYYY-MM-DD>`,
  where `date_from` is the window's first day and `date_to` its last day
  **clamped to today** - the filter form refuses future dates (US 46).
- A **deactivated vendor keeps the row but loses the link** (rendered with an
  "(Inactivo)" note): the list's vendor filter only accepts active users, so
  the link would open the list unfiltered - a link that looks like a filter
  and is not one is worse than no link (US 47).
- Empty state: "No hay ventas registradas en este período, así que no hay
  vendedores en el ranking." (US 52).
- Heading: "Top 5 de vendedores por importe de ventas registradas (incluye
  anuladas)".

### Product ranking (top 5)

- Own aggregation `product_ranking_section`: products ordered by units
  descending, tie-break amount descending, then name ascending, then `pk`;
  at most 5 rows; shows units and amount (US 48).
- A deactivated Product stays in the ranking when it moved inside the window:
  the ranking reports what sold, not what the catalog offers today.
- **No product filter is invented**: there is no link to a sales list filtered
  by product, because that screen does not exist (US 49). The only way out of
  a row is the product catalog (`products:admin_list`), and only for a viewer
  holding `products.view` - a permission that gates the link, not the section
  (US 50).
- Empty state: "No hay ventas registradas en este período, así que no hay
  productos en el ranking." (US 52).
- Heading: "Top 5 de productos por unidades en ventas registradas (incluye
  anuladas)".

### Catalog counts

- **Clientes activos** (`Client.objects.filter(is_active=True).count()`) and
  **Productos activos** (`Product.objects.filter(is_active=True).count()`):
  instantaneous, period-independent, `0` when the catalog is empty (US 28-29).
- Each card carries its own permission, so either half can stand alone.

### Inventory counts (dated amendment 2026-11; shipped with inventory-admin ticket 10)

- **Agotados** and **Existencia baja** counters plus the note "N productos con
  control activo": Products with control active **and** `Product.is_active=True`
  (full contract in `docs/ui-specs/inventory-admin.md`). A commercially inactive
  Product is excluded even when its balance is zero; an uncontrolled Product is
  never agotado.
- The note's total uses **exactly that same scope**: it counts controlled
  **catalog-active** products only, so it is the denominator of the two alert
  counters and never a larger population. A commercially inactive Product with
  active control appears in Existencias (dimmed, chip "Producto inactivo") and in
  none of the three figures.
- Each counter links to Existencias (`inventory:stocks`) with its matching
  filter; the total links unfiltered.
- One grouped query inside `inventory_section`; no top-5, no chart, no period
  dependence.
- Permission: `inventory.view` (without it the section is absent and the
  aggregation is never invoked).

## Section authorization

Single composition point `apps/reports/services.py::dashboard_sections(user,
period)`: it reads the viewer's effective permissions **once** and only then
invokes the aggregations the viewer may see. A section without its permission
is **absent from the DOM and never computed** (the aggregation is not even
invoked - asserted by tests with mocks); an authorized section with no data is
**present and zeroed**, with its own empty state. Those are deliberately
distinct states (US 57-58).

| Section | Effective permission |
|---|---|
| Sales cards, comparison, average, trend, both rankings | `sales.view_all` |
| Clientes activos | `customers.view` |
| Productos activos | `products.view` |
| Agotados, existencia baja y total con control activo | `inventory.view` |
| Product rows' catalog link | `products.view` (gates the link, not the ranking) |
| Module cards | their own per-item codename |
| Sidebar "Dashboard" entry, hub access | role decision, not a permission |

No new codename, no group-name check, no group name as a permission
substitute (US 13-14, 95-96).

## Module grid ("Administración")

Six cards, permission-filtered per item (`ADMIN_MODULE_NAV` in
`apps/accounts/navigation.py`), all pointing at the module's own shell screens
- **never** at a Django Admin changelist, which would answer the business
Administrator (this screen's only audience) with a 403 since ADR 0014 (US
53-54):

| Card | Permission | Destination |
|---|---|---|
| Usuarios | `users.view` | `accounts:users_list` |
| Clientes | `customers.view` | `customers:admin_list` |
| Productos | `products.view` | `products:admin_list` |
| Listas de precios | `price_lists.view` | `pricing:admin_list` |
| Ventas | `sales.view_all` | `sales:admin_sales_list` |
| Auditoría | `audit.view` | `audit:list` |

## Performance and failure behaviour

- **Query budget, measured** (dashboard-extension ticket 07;
  `apps/accounts/tests/test_dashboard_query_budget.py`): the metrics sections
  cost at most **8 queries** and do not grow with row volume; the **full GET**
  costs at most **14 queries**, pinned as the ceiling on the reference
  scenario. The reference scenario is an active non-superuser
  `Administrador` holding the full group baseline, `GET /panel/?periodo=7dias`
  (the most expensive period, because it draws the trend), over a database
  that already holds Sales, Clients and Products (12 Sales across the window,
  4 Clients, 4 Products, 3 vendors): 2 authentication reads (session +
  account), 1 role gate, 3 effective-permission reads, the six sales/catalog
  aggregations, the inventory section's one grouped query, and the single
  `CompanyLogo` read behind `company_identity()` (company-identity ticket 02).
  The first measurement was **19** queries; the gap was closed
  by having the view read the role decision and the effective permissions
  **once** and hand both to the sidebar, the module grid and the section
  composition point - the budget was met by removing redundancy, never by
  lowering the objective (US 57).
  **Dated notes 2026-11:** the sidebar inventory alert badge (ticket 09) added
  its one count to every full load, taking the GET to **13**. Ticket 10 then
  added the inventory section as one grouped query and handed that query's
  two alert counters to the badge, so the dashboard still measures **13** and
  does not pay a second inventory read; the section ceiling is 8 while the
  reference page spends 7 (six aggregations plus the shared inventory query).
  **Dated note 2026-11-15 (ADR 0019, company identity):** ticket 01's
  `company_identity()` context processor is configuration-only and adds **no**
  query to the full load, so the ceiling stayed **13**. **Ticket 02 landed
  (2026-11-16):** the same composition point reads the `CompanyLogo` singleton
  once per render, so the measured **full GET ceiling is now 14** (13 + the one
  identity read) and `test_dashboard_query_budget.py` pins it. The section
  ceiling stays **8** because the company read is not a dashboard section
  aggregation.
  `SECTION_TABLES` includes `inventory_stocklevel`, and the suite pins both
  the one-inventory-statement cost for a holder and the absence of any
  inventory statement for a viewer without `inventory.view`.
- Any unexpected error **propagates** to standard error handling: with a
  single render there is no partial-failure state, and the screen never
  presents partial data as complete (US 59).
- Responsive layout with comfortable touch targets on both mobile and desktop
  (US 60); the sidebar complements this screen, it does not replace it.

## Out of scope (unchanged by the extension)

Custom date ranges, charting libraries, client-side chart JavaScript,
WebSockets/SSE/polling, auto-refresh, a refresh button, caching of any kind,
precomputed summaries, new endpoints, new models or migrations, and new
catalog permissions. The dated 2026-11 inventory section adds no exception:
one grouped counter query, no inventory top-5 and no chart. See
`docs/spec-mvp.md` -> "Out of Scope" for the dated amendment that governs this
boundary.

## Test seams

- **S1 - HTTP over the Dashboard view** (`apps/accounts/tests/test_dashboard*.py`):
  period fallback and codes, section presence/absence by effective permission,
  aggregations asserted not invoked when unauthorized, copy and money output,
  six module cards returning 200, deep-links and the unlinked inactive-vendor
  row, SVG accessibility markup, `aria-current`, query budget and
  non-growth, and the inventory section's presence/absence by `inventory.view`
  with its counters linking to filtered Existencias.
- **S2 - service aggregations** (`apps/reports/tests/test_dashboard_*.py`):
  exact numeric contracts without rendering - window cuts (day 31 vs a 30-day
  previous month, day 1), local-day resolution, zero/`—` semantics, ranking
  order/ties/limit, trend buckets, and `inventory_section`'s counter scope
  (control active, catalog-active only, uncontrolled never agotado).
