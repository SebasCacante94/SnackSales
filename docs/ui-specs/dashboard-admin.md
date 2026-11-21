# UI Spec: Dashboard de Administrador (`/panel/`)

Status: implemented and verified against code and tests (2026-10). The daily
trend evolution was approved on 2026-11-18 (ADR 0020) and implemented ticket by
ticket: tickets 01-05 shipped on 2026-11-18, and the browser acceptance pass
(ticket 05) was executed the same day, with its checklist and evidence recorded
below. UIX-105 (2026-11-18) homogenized the screen's card surfaces, reduced the
repeated cancelled-Sales caveat to one legend beside the period chips, replaced
the lone variation dash with a sentence, removed the duplicate
maximum/last line under the chart and strengthened the chart's hover/click
affordance. UIX-106 (2026-11-19) widened the desktop container to
`max-w-6xl`, paired the rankings and the operational summaries in a
two-column grid from `lg`, and moved the module grid to mobile only.
BUG-107/UIX-107 (2026-11-19) gave the variation line its semantic colours,
collapsed the no-previous-data state to one sentence with no signed delta,
added the third KPI's own comparison line, aligned the rankings' numeric
columns and made Back/Forward re-render the dashboard instead of restoring a
stale chart snapshot. BUG-109/UIX-109 (2026-11-19) closed the history migration
gap and synchronized the shell on a cache miss; UIX-110 (2026-11-19) keeps the
chart mounted across a period change, updates it in place, and raises the card
border to `gray-300`; BUG-110/UIX-116 (2026-11-20) makes that in-place update
atomic and animation-free so the chips, the cards and the bars change in the
same frame, and reserves the chart's height from the first paint so the card
does not grow while the runtime loads; BUG-111/UIX-117 (2026-11-20) moves the
no-JavaScript hiding from a `<noscript><style>` - which htmx's template
parsing turned into a real stylesheet on a live page - to the shell's
`html:not(.js)` rule, so the reserved height also holds when the dashboard is
reached through an htmx navigation; BUG-112/UIX-118 (2026-11-20) replaces the
whole-content period swap (and its `hx-preserve` canvas move) with an
Administrator-only fragment that swaps only the summary, rankings and trend
data through OOB elements, keeping the chart card and its instance static;
BUG-113/UIX-119 (2026-11-20) opts the dashboard root out of browser scroll
anchoring, so the first period change after arriving from another section
keeps the page at the top instead of landing it scrolled down.
This specification is its authority. The rest of the screen is
the 2026-10 extension approved by the product owner (see `docs/spec-mvp.md` ->
"Dashboard del administrador" -> "Dashboard scope extension", and
`docs/PRD.md` -> "Alcance" for the dated amendment). It does not rewrite the
original MVP dashboard (four month-scoped metrics, no charts - stories 63-64 of
`docs/spec-mvp.md`), which remains the historical baseline.

The 2026-10 extension has no ADR: it was approved as easy-to-reverse and not
surprising out of context. The 2026-11-18 trend evolution does have one, because
it introduces a vendored browser dependency, a page-specific loading contract
and a replacement of the no-chart test contract; ADR 0020 governs it.
`docs/spec-mvp.md` is kept as the historical record; it is not rewritten for
this capability, and its 2026-11-18 dated note preserves the 2026-10 text.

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
- Rendering is a **synchronous full GET** plus an **Administrator-only period
  fragment**: the page itself is one server render (no auto-refresh, no
  per-widget requests, no refresh button, no cache), while a period chip
  requests `/panel/periodos/` (`accounts:dashboard_periods`) and applies its
  out-of-band swaps. The fragment never renders the shell, never swaps
  `#main-content` and never writes. Since BUG-112/UIX-118 the chart card is
  static across period changes: only the summary (selector + sales cards), the
  rankings and the trend data are replaced, so the same canvas and Chart.js
  instance update in place with `chart.update('none')`. When the page has no
  chart yet, the fragment replaces the whole trend slot (or removes it for
  Hoy) instead.
- **Back/Forward re-renders, never revives markup** (BUG-107/UIX-107,
  BUG-109/UIX-109). The dashboard root carries `hx-history="false"`, so htmx
  does not store a history snapshot of this page: a snapshot would restore the
  KPI markup and a blank chart canvas whose inline script does not run again,
  leaving the chart, its selection panel and the containers visibly out of step
  until a manual reload. On history navigation htmx therefore misses its cache
  and fetches the URL fresh, which re-renders the period named by the address
  bar and re-runs the chart bootstrap. The Application Shell declares
  `hx-history-elt` on `#main-content`, so a restore swaps only that region: the
  shell, its one-time scripts and the sidebar are never re-inserted from cached
  HTML and listeners cannot duplicate. Because htmx copies only the children of
  the response main, the shell adopts its `data-page-title`, `data-active-nav`
  and cart flags before syncing the header and sidebar, so the page the reader
  lands on never wears the previous section's title or highlight. A browser
  bfcache restore is still revalidated by the shell's persisted-`pageshow`
  reload; a history cache miss is already a fresh server response, so it is not
  reloaded a second time. The dashboard also purges its own legacy cache
  entries (every `?periodo=` variant) on render: htmx does not delete an entry
  saved before `hx-history="false"` existed, and such an entry would still win
  on Back with the stale shell and its repair reload. The page keeps no
  client-side period state at all: the query string is the only authority, so
  a restored URL and the highlighted chip cannot disagree.

## Desktop composition (UIX-106, 2026-11-19)

The page is one `max-w-6xl mx-auto` container. Its data area is a single
`grid grid-cols-1 gap-6 lg:grid-cols-2`, so mobile and tablet read in one
column and desktop pairs the blocks that answer together. The order is:

1. Period selector and its one legend, full width (`lg:col-span-full`).
2. The three sales KPIs, full width, `grid-cols-1 md:grid-cols-3 gap-4`.
3. The daily trend card, full width (`lg:col-span-full`), in `7dias` and
   `mes` only, exactly as before.
4. The vendor ranking and then the product ranking, one per column.
5. Existencias and Catálogo y clientes, one card each per column. The
   catalog card groups **Clientes activos** and **Productos activos**; its
   inner grid collapses to one column when only one of the two permissions
   is held. Either operational card takes the full row when the other is
   absent.
6. The module grid ("Administración") is mobile-only (`lg:hidden`): from
   `lg` the permanent sidebar already offers every destination. It stays in
   the DOM below `lg`, where the sidebar is a drawer, and keeps following
   each item's own codename.

The Existencias card groups its two alert counters and the controlled-total
note in one white surface. Each counter keeps its state-filtered link, the
note keeps the unfiltered link, and the card adds a direct "Ver existencias"
link to `inventory:stocks` only while `alert_count > 0`. Every card keeps
the UIX-105 white surface. No query, permission or data contract changes
with the layout: the module grid is still permission-filtered per item and
the section composition point still decides what exists before it renders.
The layout contract is pinned by
`apps/accounts/tests/test_dashboard_layout.py`.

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

*(Dated amendment 2026-11-19, ADR 0021: the earlier rule that included
cancelled Sales in every figure is superseded. The current rule excludes them
from the sales KPIs and is recorded below.)*

**Implementation status (2026-11-20):** sale-cancellation ticket 05 shipped
the shared `VALID_SALE_STATUSES` definition (`active` + `modified`) in
`apps/sales/models.py`, the status filter in the four sales aggregations and
the "Ventas vigentes" copy and single legend. The Administrator sales list and
the export keep every status and are unchanged; the dashboard query budget
stays at 8 section / 14 full GET because the filter rides the existing
statements.

- Every sales figure - count, amount, average, trend and both rankings -
  includes **`active` and `modified` only**. A cancelled Sale is excluded by
  its current status, even when it was registered inside the window. The
  exclusion is retroactive: a Sale registered in an earlier period and
  cancelled today no longer contributes to that period. The trend's daily
  count and daily amount are the **same population**: both come from the same
  grouped row, so they cannot diverge into different sets of Sales.
- No label may suggest net income or money actually collected. The figures are
  "Ventas vigentes" and their amount is the amount associated with those
  Sales; never "Ingresos" or "Recaudo". Since UIX-105 the status rule is
  stated **once**, in one discreet legend beside the period chips: "No incluye
  ventas anuladas · Variación vs. período anterior equivalente". Cards, chart
  headings, chart notes, the tooltip/readout count and the rankings do not
  repeat it. A net-of-cancellations metric, if ever wanted, is a new metric
  with its own name and permission.
- The Administrator sales list and the export keep every lifecycle status as
  a consultable historical record. The list's total is a filter subtotal, not
  a KPI.
- Every amount uses the application's `money` filter
  (`apps/sales/templatetags/money.py`): `$ 1.250`; a negative delta renders
  `-$ 750`. Integers end to end - no `floatformat` on this screen (US 30).
- An empty window renders `0` / `$ 0`, never blank (US 25); "no value" renders
  `—`, never a fabricated zero (US 27). The one exception is the comparison
  line: when the previous window holds no figure at all, the card prints only
  "Sin datos del período anterior" in neutral gray - no signed delta, no
  "percentage" beside it (BUG-107/UIX-107).

## Sections

### Sales cards

Three cards in one grid (2 columns on mobile, 3 on desktop), each with a
visible label defining it (US 31). UIX-105 gave every card the same white
surface in every period (`bg-white border rounded-xl p-5 shadow-sm` on this
project's Tailwind 3 Play CDN, the equivalent of the newer `shadow-xs`
scale), UIX-110 raised the border from `border-gray-200` to `border-gray-300`
for a clear edge against the shell's `bg-gray-100`, and shortened the labels
so the single legend, not three parentheticals, carries the status rule:

1. **Importe de ventas vigentes** - `SUM(Sale.total)` over the `active` +
   `modified` Sales of the window, via `money` filter.
2. **Ventas vigentes** - `COUNT(Sale)` over the `active` + `modified` Sales of
   the window.
3. **Valor promedio por venta vigente** - amount divided by count, rounded
   half-up to whole pesos for display only (never persisted); `—` when the
   window holds no Sales (US 26-27). The domain term is "Valor promedio por
   venta vigente" (`CONTEXT.md`); "ticket promedio" is deliberately not used.
   Since UIX-107 the card carries the same secondary line as the other two:
   its own average compared against the previous window's average. When that
   window has no Sales the line reads "Sin datos del período anterior", so the
   three cards keep the same height in every period.

One legend sits beside the period chips and is the only place that states the
status rule: "No incluye ventas anuladas · Variación vs. período anterior
equivalente". It renders with the selector, so it disappears with the sales
section like the chips do.

Each sales figure carries its movement against the equivalent previous window
(computed inside the same aggregation, so it can never drift onto another
window or status set):

- **Absolute delta and percentage when the movement exists**: `+$ 1.250 ·
  +33,3 %` for amounts (money filter, explicit `+` when positive), `+3 ·
  +33,3 %` for counts. A real zero movement is a movement too: it reads `$ 0 ·
  +0,0 %`, never the "no data" sentence.
- **Percentage with explicit sign, one decimal, comma separator**; when the
  previous window is zero the card reads only "Sin datos del período anterior",
  with no delta in front of it, never a lone `—`, never infinity, never a
  division by zero (US 35-36; BUG-107/UIX-107).
- **Semantic colour, never the only signal**: a rise is `text-emerald-600
  font-medium`, a fall is `text-red-600 font-medium`, and both a real zero and
  the no-previous-data state are `text-gray-400`. The text states the movement
  on its own (US 61); colour only makes it readable at a glance.
- The third card's comparison uses the previous window's own average:
  `current_total/current_count` against `previous_total/previous_count`, each
  rounded for display. A window with no Sales has no average and compares as
  zero, so "Sales today but none yesterday" reads as a -100,0 % fall rather
  than as missing data.

### Daily trend ("Tendencia") - interactive (ADR 0020, approved 2026-11-18)

**Implementation status:** implemented (tickets 01-05, 2026-11-18). Ticket 01
(2026-11-18) shipped the daily
registered-Sale count in the aggregation and in the accessible table's new
column. Ticket 02 (2026-11-18) shipped the vendored Chart.js 4.6.1 runtime,
the synchronous shell helper, the server-built payload, the interactive bar
chart with its server-formatted tooltip and the HTMX lifecycle. Ticket 03
(2026-11-18) shipped the fixed bar selection, the `aria-live="polite"` readout
with its date/amount/count, its day link copied from the matching table row,
and one accessible "Ver ventas del día" link per table row. Ticket 04
(2026-11-18) shipped the permanent maximum/last/selected labels with their
collision priority, the selected-only rule below 480 px of canvas width, the
server-rendered maximum/last summary line, the external HTML tooltip that
cannot be clipped by the canvas, and the reduced-motion behavior; it also pins
the already-present 44 px readout link target and the X-axis auto-skip.
Ticket 05 (2026-11-18) shipped the degradation and accessibility pass: the
chart region and the readout appear only with a working runtime, the
`<noscript>` message explains the JavaScript-disabled state and points at the
data disclosure, a failed load shows the fallback message instead of an empty
canvas, and the browser acceptance checklist was executed with evidence (see
"Browser acceptance checklist (ticket 05)" below). BUG-110/UIX-116 keeps that
outcome but stops the card from growing when the runtime resolves: the readout
is in the flow from the first paint and an empty placeholder reserves the
region's height until the chart replaces it. UIX-105 (2026-11-18) later
retired the selected-only rule below 480 px, made the maximum/last summary
visually hidden instead of a duplicate line, and added the hover/cursor
affordance; the current contract is described in the bullets below.

- Own aggregation `trend_section`: one grouped query returns, per local day,
  the amount (`SUM(Sale.total)`) and the count of `active` + `modified` Sales
  (`COUNT(Sale.id)`). It shares the sales window, the `active` + `modified`
  status set and `sales.view_all` with the cards (US 38, 51).
- Rendered only for multi-day windows: `7dias` (7 buckets) and `mes` (day
  1..today). **No chart for `hoy`**, and none on the first day of a month when
  `mes` still holds a single day - a single point is not a trend (US 39).
- Buckets resolve per **local day** (a Sale at 00:30 local lands on the local
  date); a day without Sales is an explicit bucket with amount `0` and count
  `0`, never a gap (US 40). A modified Sale counts once at its current total; a
  cancelled Sale is excluded and contributes neither amount nor count.
- An all-zero window renders the empty state instead of a flat chart:
  "No hay ventas vigentes en este período, así que no hay tendencia que
  mostrar." (US 41).
- **Chart.js 4.6.1, vendored and loaded per page.** The UMD bundle is
  `static/vendor/chart.js/4.6.1/chart.umd.min.js` (MIT, SHA-256 recorded); no
  CDN and no Node. The small chart-agnostic helper `static/js/charts.js`
  (about 4 KB raw, 1.6 KB gzipped) is loaded **synchronously in the shell head** and defines
  `SnacksalesCharts.load()` plus one `htmx:beforeCleanupElement` listener. It
  is synchronous on purpose: the trend bootstrap is an inline content script
  that runs during parsing and must find the helper already defined; a
  deferred helper would run after it. The helper is not the chart library:
  Chart.js is fetched only by `load()`, only when the trend bootstrap calls
  it. The library is never declared in `base.html`; a Vendor screen contains
  neither the chart element nor the bootstrap, so it downloads zero chart
  bytes. After a boosted navigation the shell document and the helper persist;
  after a full reload the head script is re-executed before any content
  script.
- **One instance per chart, no global chart variable.** The trend bootstrap
  keeps its instance in its own closure and destroys any instance returned by
  `Chart.getChart(canvas)` before creating one. On removal,
  `htmx:beforeCleanupElement` destroys the instances bound to the canvases
  inside the swapped target. Alpine is not the lifecycle owner: it initializes
  swapped content but exposes no public `destroy()` hook on `x-data`. The
  shell's reload on a persisted `pageshow` and on a cached-snapshot
  `htmx:historyRestore` rebuilds the chart after Back/Forward. The dashboard
  itself opts out of the snapshot (BUG-107/UIX-107, `hx-history="false"`), so
  its history navigation is a cache miss: the fresh response re-runs this
  bootstrap and the shell does not reload a second time.
- **A period change updates only the data, never the chart card
  (BUG-112/UIX-118).** The period chips request
  `/panel/periodos/?periodo=...&chart=0|1` instead of navigating the shell.
  The response is a fragment made only of out-of-band swaps:
  `#dashboard-period-summary` (selector + sales cards),
  `#dashboard-period-rankings` and, inside the static trend card,
  `#trend-data` (summary, payload, table and bootstrap). The chart region and
  the readout live outside the swapped blocks, so the canvas and the Chart.js
  instance never move and the bootstrap calls `chart.update('none')` in the
  same task as the OOB insertion: a period change replaces the whole day set
  and Chart.js reuses bar elements by index, so an animated update would slide
  bars from one day's column to another while the cards already show the new
  window. The old `hx-preserve` move (and its pantry) is gone; the chart card
  is not part of any swap.
  `chart=1` means the current page already has a chart, so only
  `#trend-data` is replaced. `chart=0` (the previous period was Hoy or had no
  data) replaces `#dashboard-trend-slot` with the whole card, creating the
  chart once; Hoy replaces the slot with an empty hidden element, and a
  windowed period without sales replaces it with the card's empty state.
  The fragment's summary links recompute the next `chart` value from the
  destination, so the sequence survives Hoy in either direction.
  The trigger sets `hx-select="unset"` (the fragment has no `#main-content`
  to select), `hx-swap="none"` (the OOB elements do the work) and
  `hx-boost="false"` (the explicit request is not the shell's boosted
  navigation); `hx-push-url` records the clean period URL, and `href` stays
  the full dashboard URL for the no-JavaScript path. The fragment endpoint is
  Administrator-only and runs the same `dashboard_sections` permission matrix
  as the page. The controller's arrival animation still applies to the first
  chart of the document and to a chart created by a whole-slot replacement.
  The dashboard root declares `overflow-anchor: none` (BUG-113/UIX-119): the
  summary and ranking heights follow the data, and browser scroll anchoring
  would otherwise keep a lower element fixed and land the view down after the
  first period click following an arrival from another section.
- **Data and formatting.** The payload comes from the same `TrendSection` as
  the table: ISO day, long and short labels, integer amount, amount label
  (`money`), integer count, count label, the index of the maximum day and the
  Y-axis ticks. Amounts and dates are formatted by the server; JavaScript never
  formats COP or reconstructs a local day. The count label reads
  "Ventas vigentes: N" and does not repeat the status rule: the
  page legend owns it once (UIX-105). The payload contains **no sales URL**.
- **Interaction and exact readout.** Clicking or tapping anywhere in a day's
  column selects that day. The whole column is the hit area
  (`interaction.mode: "index"`, `intersect: false`, `axis: "x"`), so a tap
  between two short bars still lands on its day. Over the plot the pointer
  becomes a hand and the hovered bar lightens (UIX-105 affordance); the
  selected bar darkens. The lower panel then shows the date, the exact amount
  and "Ventas vigentes: N" (the page legend already states that cancelled
  Sales are excluded) plus "Ver ventas del día". It is an
  `aria-live="polite"` region, so the text - not only the colour change -
  announces the selection. On selection the bootstrap copies the `href` from
  the matching table row into the panel, so the link is generated by the
  Django URL system (`{% url 'sales:admin_sales_list' %}` with `date_from` and
  `date_to` equal to the day) and no path literal exists in JavaScript or in
  the payload. If the row has no link, the panel link stays hidden.
  Without a selection the panel invites the user to select a day. A day with
  no Sales shows `$ 0` and `0 ventas vigentes`, never a blank.
- **Precision.** Permanent labels mark the maximum, the last and the selected
  day above their bars at **every width**, with collision priority selected >
  maximum > last; a label that would collide is skipped, never overprinted
  (UIX-105 retired the old below-480 px rule that hid two of the three). The
  tooltip (date, amount, count) serves any other point, and the chart's lower
  panel is the selected-day detail rather than a second maximum/last line.
  A server-rendered maximum/last summary remains in the DOM as `sr-only`
  text - canvas labels are not text - so assistive technology still receives
  both anchors even when a floating label is skipped. Hiding a label never
  hides the value: it stays in the readout, the accessible summary or the
  table.
- **Precision implementation (ticket 04, 2026-11-18; UIX-105, 2026-11-18).**
  The permanent labels are drawn by a small Chart.js plugin in the trend
  bootstrap, not by CSS or extra DOM. Each label carries the server's
  `amount_label`, prefixed `Máx.`, `Últ.` or `Sel.`, is placed above its bar
  and is kept inside the chart area on both axes. Candidates are checked in
  priority order, so a day that is both maximum and last receives one label
  and a colliding lower-priority label is skipped without overprinting. The
  maximum anchor comes from the payload's `peak_index`, which
  `apps/reports/chart.py` computes from `TrendSection.peak_bucket`; JavaScript
  never re-derives the earliest-on-tie rule. The server-rendered summary uses
  the same `peak_bucket` (the earliest day on a tie) and
  `TrendSection.last_bucket`: the same anchors the labels use and the same
  buckets the table lists. It is visually hidden (UIX-105). The readout link
  carries `min-h-11` (44 px).
  The arrival animation is 180 ms and is disabled entirely under
  `prefers-reduced-motion: reduce`; a selection repaints with
  `chart.update('none')` at every preference. The tooltip is an **external
  HTML box**, not a canvas drawing: Chart.js clamps its canvas tooltip to the
  canvas, but the count line could still be cut at the first or last bar on a
  phone. The DOM box is clamped inside the chart region on both axes and its
  title, amount and count come from the same server-formatted callbacks; the
  first and last bar were checked in the S3 checklist (ticket 05). X-axis ticks
  auto-skip with no rotation, and the canvas fills its fixed-height container
  with no horizontal scroll.
- **The table is independent, not a chart controller.** The equivalent data
  table stays in the DOM behind a native `<details>` ("Ver los valores por
  día"), with one row per day: "Día", "Importe de ventas vigentes", "Ventas
  vigentes" and a "Ver ventas del día" link. Clicking a row does **not**
  update the readout and rows have no selected state; the table is the
  complete, keyboard-operable alternative, and each row carries its own link.
  The canvas is `role="img"` with an accessible name and description, and is
  not a tab stop: 31 tab stops would be worse than the table.
- **Mobile.** Dedicated relatively-positioned container with a fixed height and
  `maintainAspectRatio: false`; `interaction.mode: "index"` with
  `intersect: false` and `axis: "x"` selects the nearest day column, so a tap
  does not require hitting an 11 px bar at 360 px. X labels are auto-skipped.
  No horizontal scroll; the panel stacks below with a 44 px link target.
  Verified at 360, 390 and 412 px in the S3 checklist (ticket 05): no
  horizontal scroll and non-overlapping X labels at all three widths. UIX-105
  keeps the three permanent labels as candidates at those widths too; the
  collision rule drops one only when it would otherwise overprint another.
- **Surface.** UIX-105 places the heading, description, chart, panel and
  disclosure inside one white card, the same surface as the KPI and ranking
  cards. The disclosure sits below the panel behind a divider, so it reads as
  part of the chart rather than as an unrelated line.
- **No JavaScript and failures.** The period chips keep a full-page `href`,
  so a page without JavaScript navigates the whole dashboard as before; the
  `hx-get` fragment is simply ignored. The chart region ships `hidden` and is
  revealed only once the bootstrap has a runtime to draw with. BUG-110/UIX-116
  reserves its space from the first paint: an empty placeholder of the same
  height stands in for the region and the readout invitation is already in the
  flow, so mounting the chart never moves the cards below. The shell's
  `html:not(.js)` rule hides the placeholder and the readout, and the
  `<noscript>` message states
  that the interactive chart needs JavaScript and points at the "Ver los
  valores por día" disclosure, which keeps its values and links. If the helper
  is missing, Chart.js fails to load or the load times out (the helper gives up
  after 10 seconds), the bootstrap hides the placeholder, the region and the
  readout, and shows the fallback message in their place, leaving the table
  usable. The information never depends on the library.
- Heading: "Importe diario de ventas vigentes" (US 44). The status rule is
  stated once in the legend beside the period chips, not in the heading, the
  description or a second note under the chart (UIX-105).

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
- Empty state: "No hay ventas vigentes en este período, así que no hay
  vendedores en el ranking." (US 52).
- Heading: "Top 5 de vendedores por importe de ventas vigentes". The
  ranking renders in its own white card (UIX-105) and does not repeat the
  status rule. The amount header and every amount cell are
  right-aligned with `text-right tabular-nums`, and rows are separated by one
  `divide-y divide-gray-100` rule (UIX-107).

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
- Empty state: "No hay ventas vigentes en este período, así que no hay
  productos en el ranking." (US 52).
- Heading: "Top 5 de productos por unidades en ventas vigentes". The
  ranking renders in its own white card (UIX-105) and does not repeat the
  status rule. Both numeric columns (units and amount) are
  right-aligned with `text-right tabular-nums` under their right-aligned
  headers, and rows share the same `divide-y divide-gray-100` rule as the
  vendor ranking (UIX-107).

### Catalog counts

- **Clientes activos** (`Client.objects.filter(is_active=True).count()`) and
  **Productos activos** (`Product.objects.filter(is_active=True).count()`):
  instantaneous, period-independent, `0` when the catalog is empty (US 28-29).
- Each count carries its own permission, so either half can stand alone.
- UIX-106 groups both counts in one card titled **Catálogo y clientes**, the
  operational companion of Existencias on desktop. The inner grid uses two
  columns when both permissions are held and one when only one is.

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
- UIX-106 groups the two counters and the note into one white card, pairs it
  with **Catálogo y clientes** on desktop and adds a direct "Ver existencias"
  link to the unfiltered list only when one of the two alerts is non-zero.
  The counters and the note keep their existing links.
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

Since UIX-106 the grid is **mobile-only**: the whole section carries
`lg:hidden`, because from `lg` the permanent sidebar already offers exactly
these six destinations. It remains in the DOM below `lg`, where the sidebar
is a drawer, so the shortcuts stay one tap away, and the data still comes
from the same permission-filtered `admin_nav`.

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
  aggregation. **ADR 0020 (2026-11-18):** the trend's daily count rides the same
  grouped statement, so the trend still costs exactly one query and both
  ceilings are unchanged. **Historical documentation drift (2026-11-18):** the
  historical `docs/spec-mvp.md` still records a full GET target of 13 and
  measurements of 12/13/13. That text predates company-identity ticket 02, whose
  single `CompanyLogo` read raised the measured and pinned ceiling to 14. The
  operative figure is 14; the document is not rewritten, and its dated note
  records the drift.
  `SECTION_TABLES` includes `inventory_stocklevel`, and the suite pins both
  the one-inventory-statement cost for a holder and the absence of any
  inventory statement for a viewer without `inventory.view`.
- Any unexpected error **propagates** to standard error handling: with a
  single render there is no partial-failure state, and the screen never
  presents partial data as complete (US 59).
- Responsive layout with comfortable touch targets on both mobile and desktop
  (US 60); the sidebar complements this screen, it does not replace it. The
  widened desktop composition and the mobile-only module grid are pinned by
  `apps/accounts/tests/test_dashboard_layout.py` (UIX-106).

## Out of scope (as of ADR 0020)

Custom date ranges, a previous-period comparison series in the trend (the cards
keep their existing numeric comparison), units sold, distinct
clients attended, profit/expense/margin metrics, drill-down into products or
clients inside the dashboard, charts for the rankings, WebSockets/SSE/polling,
auto-refresh, a refresh button, caching of any kind, precomputed summaries, new
endpoints, new models or migrations, and new catalog permissions. Chart.js is
approved **only** for the daily trend; a second chart is a new decision with its
own justification. Static compression is a separate infrastructure task and is
not implemented by this specification; its pending deployment configuration is
recorded in `AGENTS.md` §21. See ADR 0020 and, for the historical boundary,
`docs/spec-mvp.md` -> "Out of Scope".

## Test seams

- **S1 - HTTP over the Dashboard view** (`apps/accounts/tests/test_dashboard*.py`):
  period fallback and codes, section presence/absence by effective permission,
  aggregations asserted not invoked when unauthorized, copy and money output,
  the single "No incluye ventas anuladas" legend and the exclusion of
  cancelled Sales from every sales figure,
  the white card on every KPI, the chart and both rankings in all three periods,
  the variation lines' text and semantic colour in the four states (rise, fall,
  real zero, no previous data), the third card's own comparison in every
  period, the rankings' right-aligned tabular numeric columns and shared row
  dividers, the dashboard's `hx-history="false"` opt-out and its legacy-entry
  purge, the shell's `hx-history-elt` restore region and its adoption of the
  fresh response's page/nav attributes on a history cache miss, the
  `#trend-live` preserved chart region and the in-place controller update, six module cards returning
  200, deep-links and the unlinked inactive-vendor row, the trend's canvas
  accessibility attributes, its exact vendored asset path, the payload/table
  parity, the Django-generated day links (one per row, with its accessible name
  and its day filter), the fixed readout's `aria-live` contract and its 44 px
  link target, the visually hidden maximum/last summary and its parity with the
  table, the no-JS fallback, the absence of any chart asset on
  Vendor screens, `aria-current`, query budget and non-growth, the widened
  desktop grid and its full-width/pairing rules, the mobile-only module grid,
  and the inventory section's presence/absence by `inventory.view` with its
  counters linking to filtered Existencias and its alert-only "Ver
  existencias" exit.
- **S2 - service aggregations** (`apps/reports/tests/test_dashboard_*.py`):
  exact numeric contracts without rendering - window cuts (day 31 vs a 30-day
  previous month, day 1), local-day resolution, zero/`—` semantics, the
  average's own movement against the previous window's average, ranking
  order/ties/limit, trend buckets including the daily count and its parity with
  the daily amount, and `inventory_section`'s counter scope (control active,
  catalog-active only, uncontrolled never agotado).
- **S3 - browser acceptance checklist** (manual, executed 2026-11-18; results
  and evidence recorded in the next section): hover, touch, selection, readout,
  day link, first/middle/last bar, a day that is both selected and maximum
  (single `Sel.` label, collision priority), 31 days at 360/390/412 px without
  horizontal scrolling and with non-overlapping X labels, a complete external
  tooltip at the first and last bar, direct load, sidebar navigation, period
  change, Back and Forward, the keyboard disclosure, JavaScript disabled,
  Chart.js blocked and a stalled Chart.js request. No Playwright or JavaScript
  harness is added.
- **S4 - vendored runtime source seam**
  (`tests/test_vendored_chart_runtime.py`): the artifact's hash, license and
  provenance, the helper's memoized load, its 10-second timeout and its one
  cleanup listener, the bootstrap's instance/fallback lifecycle and the
  hidden-until-ready chart region and readout, and the selection/readout code
  contract - the click callback, the highlight, the server-formatted readout
  labels, the row-href copy and the hidden link when a row has no href - plus
  the permanent-label contract: the three anchors and their priority order,
  the server-carried `peak_index`, the collision skip at every width (UIX-105
  retired the compact rule), the anchors, the reduced-motion branch, the
  external tooltip clamp and the X-axis auto-skip; and the UIX-105 affordance:
  the hand cursor across the plot, the `hoverBackgroundColor` lightening, the
  `axis: "x"` interaction and the cursor reset on mouseleave.
  It asserts the shipped sources, not a browser run; S3 still owns behaviour.

## Browser acceptance checklist (ticket 05, 2026-11-18)

Executed on 2026-11-18 against the development server and the local
PostgreSQL database, in Chrome 157 headless driven over the DevTools protocol
from a throwaway script kept outside the repository. No Playwright, Selenium or
JavaScript harness is added to the suite. The run used the densest window the
screen can draw: **31 daily buckets**, by pinning the throwaway server's
`timezone.localdate` to 2026-12-31 (no application code change). The reference
data was "Este mes" from 1 to 31 December 2026: 4 registered Sales on 2, 10, 20
and 30 December, a maximum of `$ 500.000` on 30 December, and zero-valued
first, middle and last bars. Every check below passed (25/25); screenshots and
the machine-readable result list live with the ticket evidence
(`.scratch/dashboard-trend-chartjs/evidence/`, git-ignored) and are attached to
the PR.

| Check | Result |
|---|---|
| Direct load of `/panel/?periodo=mes` | Pass: 31 buckets, canvas 896 px, chart instance created |
| Canvas contract | Pass: `role="img"`, accessible name, `aria-describedby="trend-description"`, `tabIndex` -1 |
| Table parity | Pass: 31 rows and 31 day links for 31 payload days |
| Hover first / middle / last bar | Pass: external tooltip shown for 01/12, 16/12 and 31/12, fully inside the chart region |
| Selection and readout | Pass: 30/12/2026, `$ 500.000`, "Ventas vigentes: 1" (the ticket-05 run predates UIX-105, when the count still carried "(incluye anuladas)"; the current panel states the count once, with the page legend owning the status rule) |
| Readout day link | Pass: `/ventas/?date_from=2026-12-30&date_to=2026-12-30`, copied from the matching table row |
| Selected = maximum | Pass: a single `Sel. $ 500.000` label, no overprinted `Máx.` label |
| Touch selection at 390 px | Pass: after a reload with no selection, `Input.dispatchTouchEvent` filled the readout with 30/12/2026, `$ 500.000` and "1" |
| 360 / 390 / 412 px / 31 days | Pass: document and body scroll width equal the viewport; canvas 328/358/380 px; X labels auto-skipped, no overlap |
| Period change (boosted) | Pass: "Últimos 7 días" rebuilt the chart with 7 buckets |
| Back | Pass: Back restored "Este mes" and rebuilt the 31-bucket chart |
| Forward | Pass: Forward returned to "Últimos 7 días" and rebuilt the 7-bucket chart |
| Sidebar navigation | Pass: Clientes -> Dashboard rebuilt the chart |
| Keyboard path | Pass: zero focusable controls inside the chart region; Enter opened "Ver los valores por día" and the first day link received focus with its accessible name |
| JavaScript disabled | Pass: `<noscript>` message rendered, 31 table rows and 31 day links, chart region and readout `display: none` |
| Chart.js blocked | Pass: fallback message shown, region and readout hidden, 31 table rows and 31 day links still present |
| Stalled Chart.js request | Pass: the helper's 10-second timeout rejected, the fallback replaced the chart surfaces, and the 31-row table stayed available |

Historical note (UIX-110, 2026-11-19; BUG-110/UIX-116, 2026-11-20;
BUG-112/UIX-118, 2026-11-20): the period-change rows above describe the
pre-UIX-110 behavior, when the boosted swap rebuilt the chart with the new
bucket count. UIX-110 preserved the chart and readout and updated them in
place; BUG-110/UIX-116 then removed the animated interpolation and the
one-frame gap between the new cards and the new bars. BUG-112/UIX-118 replaced
the preserve move with an in-place fragment: the chart card is static and only
the summary, rankings and trend data are swapped. Back/Forward still land on a
fresh server render and rebuild the chart when no card survives.

Known presentation caveat: in development the page's styling comes from the
Tailwind Play CDN, which is a script (see `AGENTS.md` §21), so a
JavaScript-disabled capture is unstyled even though the `<noscript>` message,
the summary, the disclosure, the table rows and the day links are all present
and readable. The compiled Tailwind stylesheet for production is still pending
infrastructure (the standalone CLI stage does not exist yet); until it replaces
the Play CDN, a JavaScript-disabled screen is expected to be unstyled in every
environment. That is a styling/build gap, not a regression in the screen's
markup or in its data availability.

### UIX-105 browser pass (2026-11-18)

The card, microcopy and affordance changes were checked in the same
development environment on 2026-11-18, against the real development data (2
active Clients, 3 active Products, Sales across the month) and through the
real page (a signed-in render served as a static snapshot so Chrome could
load the Tailwind CDN and the vendored Chart.js). Captures live in
`.scratch/dashboard-admin-ui-polish/evidence/` (git-ignored):

| Check | Result |
|---|---|
| `hoy`, `7dias`, `mes` KPI grid | Pass: three white cards in every period, the same border, radius, padding and shadow |
| Daily chart and both rankings | Pass: each in its own white card in the two multi-day periods; the chart card contains heading, description, plot, panel and disclosure |
| Single legend | Pass: "No incluye ventas anuladas · Variación vs. período anterior equivalente" appears once, beside the chips; no status caveat remains in a card, heading or note |
| Variation without a previous figure | Pass (historical: BUG-107/UIX-107 later removed the signed delta from this state and renamed the sentence to "Sin datos del período anterior") |
| Floating labels and lower panel | Pass: `Máx.` above the peak and `Últ.` at the last day; no visible duplicate summary line; the panel shows the invitation before a selection |
| Selected day | Pass (synthetic click over 12/11): `Sel. $ 617.900`, dark bar, tooltip `12/11/2026 / $ 617.900 / Ventas registradas: 17` (historical label; the current label is "Ventas vigentes"), panel with date, amount, count and "Ver ventas del día" |
| Disclosure | Pass: "Ver los valores por día" sits inside the chart card behind a divider |

Limitation, stated honestly: the desktop captures used Chrome headless at
1440 px; Windows Chrome headless clamps its layout viewport to 500 px, so the
390 px capture was clipped and is not used as evidence. The chart's responsive
container and X-axis auto-skip are unchanged from the ticket-05 mobile pass;
UIX-105 only narrows the canvas by the card padding and keeps all three
floating labels as candidates, with the collision rule and the `sr-only`
summary preserving the values. A future CDP device-metrics run should repeat
the 360/390/412 px checks if the card padding changes again.

### UIX-106 browser pass (2026-11-19)

Checked on 2026-11-19 in the development environment with Chrome headless
over a signed-in render of the real development data (3 Sales in the last
7 days, 2 active Clients, 3 active Products). Captures live in
`.scratch/dashboard-admin-uix106/evidence/` (git-ignored):

| Check | Result |
|---|---|
| Desktop at 1920 px | Pass: `max-w-6xl` container centered; selector and legend on their own full-width row |
| Desktop KPI row | Pass: exactly three cards side by side |
| Desktop chart row | Pass: the daily trend card spans the full width below the KPIs |
| Desktop rankings | Pass: Top 5 vendedores on the left and Top 5 productos on the right, in one row |
| Desktop operational row | Pass: Existencias on the left and Catálogo y clientes on the right, in one row |
| Desktop module grid | Pass: no "Administración" grid at the foot of the 1920 px page; the permanent sidebar carries the same destinations |
| Narrow viewport at 500 px | Pass: one column, stacked KPIs, chart and both rankings; operational cards and their inner two-column counters remain readable |
| Mobile module grid | Pass: the six permission-filtered shortcuts still render below the operational cards, where the sidebar is a drawer |
| Horizontal scroll | Pass: the captures show no horizontal scrollbar or clipped column at either width |

Limitation: Windows Chrome headless clamps its layout viewport to 500 px, so
the narrow capture is 500 px rather than 360/390/412; no device-metrics run is
claimed. The responsive breakpoints are the deterministic Tailwind classes
pinned by `apps/accounts/tests/test_dashboard_layout.py`.

### BUG-107 / UIX-107 (2026-11-19)

The report arrived with captures of an older render (no white cards, the
pre-UIX-105 wording) plus four current complaints: Back/Forward artifacts,
variation semantics, the third card's missing line and the rankings' numeric
alignment. The card surfaces were already in place from UIX-105/UIX-106 and
were re-verified rather than rebuilt. This pass shipped:

- `templates/reports/dashboard.html`: `hx-history="false"` on the page root;
  the three KPI variation lines now share `change_tone`, print the signed
  delta only when `SalesChange.has_comparison` is true, and print
  "Sin datos del período anterior" alone otherwise. The average card gained
  its secondary line.
- `apps/reports/services.py`: `SalesChange.has_comparison`,
  `NO_COMPARISON_LABEL = "Sin datos del período anterior"`, and
  `SalesSection.average_change` computed from the same single aggregate.
- `apps/reports/templatetags/indicators.py`: the one positive/negative/neutral
  class mapping (`text-emerald-600`, `text-red-600`, `text-gray-400`).
- `templates/reports/_vendor_ranking_section.html` and
  `_product_ranking_section.html`: right-aligned `tabular-nums` numeric headers
  and cells, `divide-y divide-gray-100` rows.
- `templates/base.html`: `hx-history-elt` on `#main-content`, `syncUI()` on
  history restore, no reload after a history cache miss, and the reload flag
  reset on a normal load.

Verification: `apps/reports/tests/test_dashboard_metrics.py`,
`apps/accounts/tests/test_dashboard_period.py`,
`apps/accounts/tests/test_dashboard_rankings.py`,
`apps/accounts/tests/test_dashboard_layout.py` and
`apps/accounts/tests/test_vendor_home_active_cart.py` pin the four variation
states, the average comparison, the ranking classes, the history opt-out and
the cache-miss branch. No browser automation harness exists in this
repository; the Back/Forward path is covered by the htmx contract the shell
declares rather than by a captured navigation. A manual browser pass remains
advisable when the deployment next exercises the dashboard, and should check:
Back from a ranking link, Back from the sales list after a period change, and
a period change followed by Forward.

### BUG-109 / UIX-109 (2026-11-19)

The follow-up report described a flash on Back: the dashboard content appeared
under the previous page's header and sidebar, followed by a full reload. The
white cards were also reported as flat. The card styles were measured in the
browser (`body` `rgb(243,244,246)`, card `rgb(255,255,255)`, border
`rgb(229,231,235)`, shadow `rgba(0,0,0,0.05)`; the exact surface class string
appears 14 times in the `mes` render - 3 KPI cards, the chart, 2 rankings,
2 operational cards and 6 mobile module cards); the attached
file is a 487-frame screen recording whose first frame is captured before the
page paints, which explains the flat-looking evidence. This pass shipped:

- `templates/reports/dashboard.html`: a small script purges this path's legacy
  htmx history entries (all `?periodo=` variants) on render. htmx does not
  delete an entry saved before `hx-history="false"`, and such an entry still
  wins on Back, restoring markup under the previous shell and triggering the
  repair reload.
- `templates/base.html`: on a history **cache miss**, the shell now parses the
  response's `#main-content` and adopts its `data-page-title`,
  `data-active-nav` and cart flags before `syncUI()`. htmx swaps only the
  children of the live main, so without this the header and sidebar kept the
  page being left. There is no second reload on a cache miss.
- Tests: `test_dashboard_layout.py` pins the purge script and the existing
  history opt-out; `test_vendor_home_active_cart.py` pins the attribute
  adoption.
- The page background stays the shell's `bg-gray-100` (not the report's
  `bg-gray-50`, which would move the card and the page closer together). The
  card class is `bg-white border border-gray-300 rounded-xl p-5 shadow-sm`;
  UIX-110 raised the border from `gray-200` to `gray-300` for a clearly
  defined edge, and `shadow-sm` is this project's Tailwind 3 equivalent of the
  newer `shadow-xs`. The classes are generated by the Play CDN and present in
  the compiled Tailwind output; the measured contrast is documented above.

Verification (one-off Edge over CDP, no repository harness): with a fabricated
legacy cache entry for `/panel/?periodo=mes`, the dashboard purged it on
reload, Back was a `cacheMiss: true` restore, the title stayed "Panel de
administración", the active nav stayed `accounts:dashboard`, and the document
was not reloaded (`window.__sameDocument === true`). The card computed styles
above were captured in the same run.

### UIX-110 (2026-11-19)

The report asked for two things: no flicker when switching between "Últimos 7
días" and "Este mes", and a slightly stronger card border. This pass shipped:

- `templates/reports/_trend_chart.html`: the chart region and readout now live
  in `#trend-live` with `hx-preserve="true"`. The payload, the summary and the
  table stay outside that region, so the server refreshes them on every
  period navigation. The bootstrap became a reusable controller
  (`window.SnacksalesTrend`): on a period swap the same canvas is found and
  `update(payload, section)` replaces labels, dataset, y-axis marks and the
  peak anchor, resets the selection/readout and calls `chart.update()`. The
  bootstrap defers its check by one task because htmx restores the preserved
  region after inserting the new content (superseded by BUG-110/UIX-116,
  which moved the boot to `htmx:afterSwap` and `chart.update('none')`, and by
  BUG-112/UIX-118, which removed the preserve move entirely: the chart card is
  static and the period fragment swaps only the data block).
- `templates/reports/dashboard.html`, `_trend_section.html`,
  `_vendor_ranking_section.html`, `_product_ranking_section.html`: the card
  border moved from `border-gray-200` to `border-gray-300` (the inner
  `gray-100`/`gray-50` tiles and table rules are unchanged).
- `apps/accounts/tests/test_dashboard_period.py`: `CARD_CLASSES` pins
  `border-gray-300`.
- `apps/accounts/tests/test_dashboard_trend.py`: `TestInPlacePeriodUpdate`
  pins the preserved region, the controller/update seams, the
  readout reset and the deferred boot.
- `tests/test_vendored_chart_runtime.py`: the peak-anchor assertion follows
  the controller's `applyPayload` seam.

Verification (one-off Edge over CDP, no repository harness): the initial
`7dias` render reported 7 labels and 7 table rows with the chart visible;
clicking "Este mes" produced the same canvas element and the **same Chart.js
instance** (`sameCanvas`, `sameChart` and `sameChartId` all true), 19 labels
and 19 rows, the "Este mes" chip active, the region still visible and the
readout reset. Selecting the peak bar then produced `12/11/2026` and the
`/ventas/?date_from=2026-11-12&date_to=2026-11-12` link from the refreshed
table. Returning to `7dias` kept the same instance and 7 labels, again with no
reload. The card border computed as `rgb(209, 213, 219)` (gray-300).

### BUG-110 / UIX-116 (2026-11-20)

The report described a flicker when alternating between "Este mes" and
"Últimos 7 días" after arriving at the dashboard from another section, absent
after reloading `/panel/`. The probe reproduced the two visible causes and the
same canvas/instance in both paths:

- **The new cards painted before the new bars.** The bootstrap deferred its
  check by one task (`setTimeout(boot, 0)`), so the server-rendered cards
  showed the new period for one frame while the canvas still held the previous
  window. The chart now boots on `htmx:afterSwap`: htmx has restored the
  preserved `#trend-live` by then and the browser has not painted yet, so both
  surfaces change together. The one-task timeout remains only as a defensive
  fallback for a script inserted outside an htmx swap, and `bootOnce` makes
  the two doors harmless to each other.
- **The animated update moved the bars between windows.** A period change
  replaces the day set, and Chart.js reuses bar elements by index, so the
  default animation slid old bars from one day's column to another (and
  through a blank frame when the count grew). The update now calls
  `chart.update('none')`: the same instance, canvas and listeners replace
  labels, values and axis marks and draw the new window in one frame. The
  first chart of the document keeps its 180 ms arrival animation, and a
  selection still repaints with `'none'`.
- **The chart card grew while the runtime loaded.** On a full load or reload
  the region and the readout were both hidden until Chart.js resolved, so the
  card painted short and then grew by roughly 300 px, pushing the rankings and
  the operational cards down. An empty placeholder now reserves the region's
  height and the readout invitation is in the flow from the first paint; the
  bootstrap swaps the placeholder for the region before the chart is built.
  The runtime is also requested while the page is parsed (the helper memoizes
  it) instead of waiting for `DOMContentLoaded`. The shell's `html:not(.js)`
  rule hides the placeholder and the readout, so the JavaScript-disabled page
  keeps the message and the table without an empty box or a dead invitation.

Files: `templates/reports/_trend_chart.html`. Tests:
`apps/accounts/tests/test_dashboard_trend.py::TestInPlacePeriodUpdate`
(preserved region, the mounted-instance update, `chart.update('none')` in the
period path and the `afterSwap`/fallback order),
`TestTrendDegradesWithoutScripting` (placeholder, readout and the no-JS
contract) and `tests/test_vendored_chart_runtime.py::TestTrendBootstrap` (the
same lifecycle seams read from the shipped partial, including the early runtime
request).

Verification (one-off Edge over CDP, no repository harness): from `/ventas/`,
the boosted Dashboard navigation rendered the 20-label "mes" chart; clicking
"Últimos 7 días" reported the same canvas and the **same Chart.js instance**
(id 0), `chart.update` with mode `none` in the same task as `htmx:afterSwap`,
and no frame with the new cards beside the old labels. After a reload,
"Este mes" behaved identically (7 -> 20 labels, same instance). The reload
screencast shows the full-height card from the first paint (placeholder plus
readout), the chart appearing inside it without moving the rankings, and no
intermediate slide or blank frame. With scripting disabled, the placeholder
and readout computed `display: none`, the region stayed hidden, the noscript
message was present and the table rows remained. The run used the local
development database and a temporary Administrator account, removed
afterwards.

### BUG-111 / UIX-117 (2026-11-20)

The follow-up report showed that the flash still appeared when arriving from
Ventas, while the same alternation after a reload looked clean. The cause was
not the chart instance or the update path (both were already the same); it was
the no-JavaScript rule itself:

- The partial hid the placeholder and the readout with a `<style>` inside
  `<noscript>`. On a **full document load** the browser treats the content of
  `<noscript>` as text when scripting is enabled, so the rule was inert and the
  reserved height worked.
- On an **htmx navigation** the response is parsed inside a `<template>`, whose
  owner document has scripting disabled. The `<style>` therefore became a real
  stylesheet when the fragment was inserted, hiding the placeholder and the
  readout **on a live page**. The card lost its reserved height and grew when
  Chart.js mounted: the flash the report kept seeing.
- A full reload did not go through the template, which is why it looked fixed.

The fix is the standard `html:not(.js)` pattern: the shell's synchronous head
script adds `js` to `<html>` before the body paints, the base stylesheet hides
the placeholder and the readout only when that class is absent, and the
`<noscript>` keeps only the message. The class survives every htmx swap because
it lives on the document element, not in the swapped content. The partial no
longer contains a `<style>` at all.

Verification (Playwright, the user's browser): with a 1.2 s delay on Chart.js,
an htmx arrival from `/ventas/` measured the placeholder at 224 px and the
readout at 46 px (`display: block`) while `chartReady` was false; after the
runtime resolved, the placeholder was hidden, the region visible and
`#trend-live` stayed at 282 px. A full load measured the same 282 px. A
110-frame audit across two period changes found no frame with the new KPI text
beside the old chart labels, no duplicate `#main-content`, and a stable
`#trend-section` height (429 px) and ranking top (745 px). The only document
height difference (1215 vs 1186 px) comes from the product ranking having three
rows in "mes" and two in "7 días", which is real data, not a repaint. With
scripting disabled, `<html>` had no `js` class, both surfaces computed
`display: none`, the noscript message was present and the seven table rows
remained.

### BUG-112 / UIX-118 (2026-11-20)

The follow-up report showed the same flash surviving the reserved-height and
`chart.update('none')` passes when the alternation happened after arriving
from Ventas. The DOM audit kept finding the same chart instance and stable
geometry, so the remaining difference was structural: every period change
still swapped the whole `#main-content`, and htmx's `hx-preserve` moved the
chart canvas through its pantry. The quiet path after a reload was the one
without that move.

This pass replaces the whole-content period navigation with an in-place
fragment:

- **New endpoint.** `accounts:dashboard_periods` (`/panel/periodos/`) is an
  Administrator-only, GET-only fragment. It resolves the same period and runs
  the same `dashboard_sections` permission matrix, then renders only OOB
  blocks. A Vendor or any non-Administrator gets `403`; it never writes.
- **Static chart card.** `_trend_chart.html` is now only the chart shell
  (`#trend-live`: placeholder, region, canvas, fallback and readout).
  `_trend_data.html` holds the summary, payload, table and bootstrap inside
  `#trend-data`. `_trend_section.html` composes both and keeps the heading,
  description and empty state. `#trend-live` no longer declares
  `hx-preserve`, so the canvas is never moved.
- **OOB period swap.** `_period_summary.html` (selector + sales cards) and
  `_period_rankings.html` are shared by the page and the fragment. The period
  chips carry `hx-get` to the fragment, `hx-target="#main-content"`,
  `hx-select="unset"` (the fragment has no main), `hx-swap="none"`,
  `hx-push-url` (clean period URL) and `hx-boost="false"`; `href` remains the
  full page for no-JavaScript.
- **Chart state hand-off.** `chart=1` means the current page already has a
  chart, so the fragment swaps only `#trend-data`. `chart=0` (previous period
  was Hoy or had no data) replaces `#dashboard-trend-slot` with the whole card,
  creating the chart once. Hoy replaces the slot with an empty hidden element;
  a windowed period with no sales renders the card's empty state. The
  fragment's summary links recompute the next `chart` value from the
  destination, so Hoy can be crossed in either direction.
- **Boot in the swap task.** The data block's bootstrap now waits for
  `DOMContentLoaded` only while the document is loading; on an htmx/OOB swap
  (`readyState === "complete"`) it boots immediately. The chart update and the
  OOB insertions happen in one task, so the KPIs, rankings, table and bars
  paint together. The controller still reuses the same canvas and instance and
  calls `chart.update('none')`.

Verification (headful Edge over CDP, local development data):

- Arrival from Ventas through the boosted Dashboard link: the dashboard
  rendered with a chart, the fragment chip attributes and the KPI on the
  current period. Clicking "Últimos 7 días" then "Este mes" kept the **same
  document marker, `#main-content`, canvas and Chart.js instance** across both
  requests; labels went 20 -> 7 -> 20, the KPI followed each period and the
  only htmx events were the OOB swaps plus the non-swapping main request
  (`hx-swap="none"`). No navigation or reload occurred.
- From `/panel/?periodo=7dias`, clicking "Este mes" fetched
  `/panel/periodos/?periodo=mes&chart=1`; the result kept the **same
  `#main-content`, the same canvas and the same Chart.js instance**
  (`sameMain`, `sameCanvas`, `sameChart` all true), changed the KPI to
  `$ 510.500` and the labels to 20, and kept `scrollY = 0` and
  `#trend-section` at 429 px. The grid geometry (selector top 89, KPI top 147,
  trend top 293, rankings top 746) was unchanged.
- Clicking "Hoy" fetched `chart=1`, removed the card (`#trend-live` absent,
  `#dashboard-trend-slot` hidden) and left the summary/rankings in place.
  Clicking "Últimos 7 días" then fetched `chart=0`, rebuilt the slot and
  created one new chart (instance id 1) with 7 labels.
- The fragment response contains no shell, no `#main-content` and no
  non-OOB page content.
- The full page and the fragment share the same partials; the full dashboard
  query budget is unchanged (the fragment is a separate request).

Tests: `TestDashboardPeriodFragment` in
`apps/accounts/tests/test_dashboard_period.py` (Administrator gate, OOB-only
response, `chart=1` vs `chart=0`, Hoy/empty-state, next-link chart state and
the sales permission gate); `TestInPlacePeriodUpdate` and the shell/no-JS
tests in `apps/accounts/tests/test_dashboard_trend.py`; and
`tests/test_vendored_chart_runtime.py` (the static shell carries no
`hx-preserve`, the data block boots with the fragment, and the period chips
opt out of the shell select).

### BUG-113 / UIX-119 (2026-11-20)

The closing report described a different residual: after arriving at the
dashboard from Ventas and changing from "Este mes" to "Últimos 7 días", the
view landed scrolled down, while a manual scroll to the top made the following
alternations stable. The period update was already in place and the chart
instance was preserved; the remaining movement was the browser's **scroll
anchoring**.

The period fragment replaces blocks whose height follows the data: the
product ranking gains or loses rows between periods and the document height
changes. With `overflow-anchor` at its default (`auto`), the browser tried to
keep a lower visible element fixed and adjusted `window.scrollY` after the
first real chip click (measured 205 px at a 1900 x 900 viewport). A full reload
had no preceding arrival/scroll state, which is why it looked clean.

The dashboard root now declares `style="overflow-anchor: none"`. The page keeps
the reader's clean position; the period update, the static chart card, the
`chart.update('none')` call, the card borders and the semantic KPI colours are
unchanged. This is a dashboard-local rule, not a global scroll policy for the
shell.

Verification (Playwright, real mouse click, 1900 x 900):

- Arrival from Ventas via the sidebar Dashboard link: `scrollY = 1`. A real
  click on "Últimos 7 días" measured `scrollY = 205` before the fix and
  `scrollY = 1` with the root rule; "Este mes" after that also stayed at 1,
  with the KPI and URL changing and the chart still mounted.
- The same click with a synthetic `element.click()` had not reproduced the
  move (no focus/real-click path), which is why the earlier probes missed it;
  the regression is pinned at the DOM contract by
  `test_the_dashboard_should_opt_out_of_scroll_anchoring`.
