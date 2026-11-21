# 0020 - Chart.js for the Interactive Administrator Dashboard Trend

The Administrator dashboard draws its daily trend as a server-generated inline
SVG (`apps/reports/templatetags/trend.py` and
`templates/reports/_trend_section.html`). The drawing is honest - it is the
amount associated with valid Sales (`active` + `modified`; the 2026-11-18
historical decision included cancelled ones and is superseded by the
2026-11-19 amendment below) - but it is
not consultable: it has no day labels, no per-day values, no hover, and the only
way to know what a bar means is to open the equivalent table. The business wants
the dashboard to become a consultation tool, with exact values, a modern
presentation and room to add further visualizations. The original decision to
avoid charting libraries was a provisional simplification taken while the
architecture was being explored; it is no longer a current restriction.

**Dated amendment 2026-11-19 (ADR 0021).** The status set of the dashboard's
sales figures is now `active` + `modified`; cancelled Sales are excluded from
the cards, the trend and both rankings. This changes the population of the
trend and its daily count, not the Chart.js scope, the interaction, the payload
shape or the query budget. The references to cancelled Sales below are
preserved as the historical record of the 2026-11-18 decision.

The product decisions that bound this change are:

- Only information the system can compute correctly is shown. The system has no
  cost, purchase-price, expense or margin data, so no profit, net income or
  collected-money figure is introduced or implied. The sales amount keeps its
  current meaning.
- The daily count of valid Sales is added to the interactive readout. It
  covers exactly the same records as the amount: `active` and `modified`;
  cancelled Sales are excluded (dated amendment 2026-11-19, ADR 0021).
- Selecting a day yields an exact readout (date, amount, count) and a link to
  the Administrator sales list filtered to that day.
- Permanent labels mark maximum, last and selected values; a tooltip serves any
  other point; the fixed readout and the accessible table remain the exact
  alternatives.
- The comparison of the trend series with the previous period is deferred. The
  chosen integration must allow it later without rebuilding the chart.

Status: accepted 2026-11-18; implemented and browser-accepted 2026-11-18
(ticket 02 shipped the vendored Chart.js, shell helper, server-built payload
and the interactive chart lifecycle; ticket 03 shipped the fixed bar
selection, announced readout and per-day links; ticket 04 shipped the
permanent maximum/last/selected labels with their collision priority, the
selected-only rule below 480 px of canvas width, the server-rendered
maximum/last summary line, the server-carried `peak_index`, the external HTML
tooltip that cannot be clipped by the canvas, and the reduced-motion behavior;
ticket 05 shipped the no-JavaScript explanation, the hidden-until-ready chart
region and readout, the failed-load fallback and the executed browser
acceptance checklist recorded in `docs/ui-specs/dashboard-admin.md`).

**Amendment 2026-11-18 (UIX-105, presentation only).** The below-480 px
selected-only rule and the visible maximum/last summary line are retired: all
three permanent labels are candidates at every width and the collision rule
drops the one that does not fit, while the summary remains as `sr-only` text
for assistive technology. The chart also gains whole-column pointer/hover
feedback and the selected-day panel replaces the duplicate line under the axis.
The decision itself - vendored Chart.js, selection, permanent labels, readout
and accessible table - is unchanged.

**Decision:**

- **Chart.js 4.6.1, vendored, is the chart runtime for the Administrator daily
  trend.** The UMD bundle is to be committed under
  `static/vendor/chart.js/4.6.1/` with its MIT license, its SHA-256 and a
  provenance note, following the Cropper.js precedent (ADR 0019). It is never
  loaded from a CDN and no Node, npm or bundler is introduced. The measured
  artifact is 210,082 bytes raw, 71,316 bytes with the gzip algorithm WhiteNoise
  uses, and 61,412 bytes with a quality-11 Brotli encoder; the gzip figure is
  byte-identical to what `whitenoise.compress` writes for that file.
- **Only the daily trend uses the library.** The rankings remain HTML tables:
  they are short lists whose exact figures are easier to compare in a table,
  and the library is adopted where it adds interaction, not as a symmetry
  requirement for every dashboard component.
- **Two load levels, deliberately separated.** `static/js/charts.js` is a small
  (about 4 KB raw, 1.6 KB gzipped) chart-agnostic helper loaded synchronously from `base.html` in
  the document head. It is not the chart library: it only exposes
  `SnacksalesCharts.load()` and installs one `htmx:beforeCleanupElement`
  listener. It is synchronous, not deferred, because inline scripts inside
  `#main-content` run during parsing and must find it already defined; a
  deferred helper would execute after them. After a boosted navigation the
  shell document persists and the helper remains loaded; after a full reload it
  is re-executed before any content script. Chart.js itself is fetched only by
  `load()`, only when the trend bootstrap calls it. It is never declared in
  `base.html` and never reaches a Vendor screen: the Vendor workspace contains
  no chart element and no bootstrap, so it downloads zero chart bytes.
- **One instance per chart, no global chart variable.** The trend bootstrap
  keeps its instance in its own closure and uses `Chart.getChart(canvas)` to
  find an existing instance before creating one. Destruction is coordinated
  with HTMX: `htmx:beforeCleanupElement` fires recursively on the element being
  removed and on all its children before removal, so the helper destroys the
  instance bound to any canvas inside the swapped target. Alpine is not the
  lifecycle owner: it initializes swapped content, but it exposes no public
  `destroy()` hook on `x-data` (its `destroyTree`/`cleanupElement` only runs
  Alpine cleanups and effects). The Application Shell already reloads the page
  on `pageshow` after a persisted history entry and on `htmx:historyRestore`,
  so Back/Forward rebuilds the chart from the server instead of restoring a
  blank canvas. *(UIX-107, 2026-11-19: the dashboard additionally opts out of
  the htmx history snapshot with `hx-history="false"`, so its Back/Forward is
  a history cache miss whose fresh response re-runs the bootstrap; the shell
  still reloads a persisted `pageshow` and any cached-snapshot restore, and
  now caches only `#main-content` via `hx-history-elt`. UIX-109, 2026-11-19:
  the dashboard purges its own legacy history entries, and a cache-miss
  restore adopts the response main's page/nav attributes before `syncUI`, so
  the header and sidebar never keep the previous page.)*
- **The aggregation stays in `reports` and keeps its single query.** `DailyBucket`
  gains a `count`; one grouped statement over the same half-open local-day
  window returns `SUM(Sale.total)` and `COUNT(Sale.id)` per day. A modified Sale
  counts once at its current total; a cancelled Sale is excluded and contributes
  neither amount nor count (dated amendment 2026-11-19, ADR 0021). A
  day without Sales is an explicit bucket with total `0` and count `0`. The
  existing query budget is unchanged: at most 8 section queries, 14 for the full
  GET, and exactly one for the trend.
- **The server remains the authority for money, dates and URLs.** Amounts and
  dates arrive in the payload already formatted by Django (`money` filter,
  `dd/mm/YYYY` and `dd/mm`); JavaScript never formats COP or rebuilds a local
  day. The payload carries no `sales_url`: the link to
  `sales:admin_sales_list` is rendered by the Django URL system with the day's
  `date_from`/`date_to` on each table row, and the bootstrap copies the `href`
  from the matching row into the readout. A path literal therefore exists
  nowhere in JavaScript or in the payload, and the permission decision stays in
  the server-rendered anchor.
- **The table is an independent accessible representation, not a chart
  controller.** Each row carries the day, the amount, the count and its own
  "Ver ventas del día" link. Selecting or clicking a row does not update the
  fixed readout and no row has a selected state; the table is the complete,
  keyboard-operable alternative for users who cannot or do not want to interact
  with the canvas. The readout is updated only by chart selection. The canvas
  is `role="img"`, has an accessible name and description, and is not a tab
  stop: adding 31 tab stops would make the page worse, and the table already
  provides the same values and actions.
- **Precision is guaranteed at every width.** Permanent labels mark the maximum,
  the last and the selected day, with collision priority selected > maximum >
  last. Below 480 px only the selected label is drawn; a server-rendered summary
  line below the chart always states the maximum and last values with their
  dates, and the tooltip, the fixed readout and the table cover any other point.
  Hiding a label never hides the value, it only moves it to the summary,
  readout or table. The maximum anchor travels in the payload as `peak_index`,
  computed by the server from the earliest-on-tie rule, so the label and the
  summary cannot disagree and JavaScript does not re-derive the rule.
- **The tooltip is an external HTML box, and the arrival animation is
  bounded.** Chart.js can clamp a canvas tooltip to the canvas, but it cannot
  guarantee that the long count line survives at the first or last bar on a
  phone; the external HTML box is the fallback this decision already recorded
  for that case, so it is the implementation rather than a canvas box whose
  safety is assumed. The box is clamped inside the chart region on both axes
  and its text still comes from the server-formatted callbacks. The bar
  arrival animation lasts 180 ms and is disabled entirely under
  `prefers-reduced-motion: reduce`; selecting a day repaints with
  `chart.update('none')` at every preference.
- **Mobile is a first-class target.** The chart lives in a dedicated,
  relatively-positioned container with a fixed height and
  `maintainAspectRatio: false`; `interaction.mode: "index"` with
  `intersect: false` selects the nearest day column, so a tap does not require
  hitting an 11 px bar at 360 px. X labels are auto-skipped, the readout is
  stacked below the chart with a 44 px link target, and no horizontal scrolling
  is introduced.
- **No JavaScript is a degraded but complete path.** The chart region and the
  readout ship hidden and are revealed only by a bootstrap that has a runtime,
  so a script-less page never shows an empty canvas or a dead invitation. A
  `<noscript>` message states that the chart needs JavaScript and points at the
  table, which remains in the DOM with its values and links. If Chart.js fails
  to load, the helper is missing or the load times out, the bootstrap shows the
  fallback message and leaves the table usable. The information never depends
  on the library.
  *Dated amendment 2026-11-20 (BUG-110/UIX-116, BUG-111/UIX-117):* the outcome
  is unchanged, but the chart's space is reserved from the first paint. The
  region still ships hidden; an empty placeholder of the same height stands in
  its place and the readout invitation is in the flow, so mounting the chart
  no longer grows the card. The shell's `html:not(.js)` rule hides the
  placeholder and the readout; a failed load hides them and shows the fallback.
  That hiding must never be a `<noscript><style>`: htmx parses a swapped
  response inside a scripting-disabled `<template>`, where the style becomes a
  real stylesheet and hides the surfaces on a live page. The runtime load also
  starts while the page is parsed rather than at `DOMContentLoaded`, sharing
  the helper's memoized request.
  *Dated amendment 2026-11-20 (BUG-112/UIX-118):* a period change no longer
  swaps the chart's card. `accounts:dashboard_periods` (Administrator-only,
  GET-only) renders OOB blocks for the period summary, the two rankings and
  the trend data; the chart card and its canvas are static and the same
  Chart.js instance is updated in place. `hx-preserve` is no longer used for
  the chart; a page without a chart receives the whole trend slot (or loses
  it for Hoy), so the chart is created once at that boundary. The
  no-JavaScript path remains a full-page navigation through each chip's
  `href`.
- **The old test contract is replaced, not weakened.**
  `apps/accounts/tests/test_dashboard_trend.py` currently asserts that the
  dashboard contains no `<canvas>`, no `<script>`, no `chart.js` and no
  `highcharts`. That contract protected the absence of a chart engine; the new
  contract protects the approved engine and its boundaries: the exact vendored
  path and version, only on the dashboard, the payload and the table agreeing
  cell for cell, the count semantics, the Django-generated day links, the
  accessible canvas attributes, the empty/`hoy`/day-1 states, the no-JS
  fallback, the unchanged query budget, and a browser acceptance checklist for
  hover, touch, HTMX navigation, period changes, Back/Forward, disabled
  JavaScript and blocked library. No Playwright or JavaScript harness is added.
- **Static compression is a separate infrastructure decision.** The chart works
  with or without it. `CompressedManifestStaticFilesStorage` would generate gzip
  and optional Brotli variants during `collectstatic`; the storage class already
  detects the `brotli` package, so enabling Brotli later is an installation
  change, not a code change. It must not be mixed into this capability: the
  known production/deployment gaps are recorded as pending infrastructure in
  `AGENTS.md` §21 and belong to their own change.

**Non-goals:** no profit, expense, margin, net-income or collected-money metric;
no previous-period comparison series in the trend (the cards keep their
existing numeric comparison); no units-sold or distinct-client
metrics; no drill-down into products or clients inside the dashboard; no
conversion of the rankings into charts; no custom date ranges, auto-refresh,
polling, websockets, caching, new endpoints, new models, migrations or
permissions; no Node, npm, bundler, CDN or tree-shaken custom build; no
compression implementation, `prod.py` creation or deployment fix in this
decision.

Depends on: ADR 0004 (server-rendered Django + HTMX, no REST API - the chart
payload is rendered with the page, not fetched from an endpoint), ADR 0006 (the
Application Shell and its `hx-boost`/`hx-select="#main-content"` navigation,
which is why the chart lives in the content and the helper in the shell), ADR
0014 (the Administrator is the audience of this screen), and ADR 0019 (the
precedent for a locally vendored, versioned, licensed browser asset with a
recorded hash). `docs/spec-mvp.md` is kept as the historical record; it is not
rewritten for this capability, and its 2026-11-18 dated note preserves the
record. `docs/ui-specs/dashboard-admin.md` and this ADR are its authority.
**Supersedes, for this capability only:** the server-generated SVG trend and
the prohibition of charting libraries recorded in the historical
`docs/spec-mvp.md` (story 92, the Trend decision, the dashboard test decision
and the out-of-scope item), and the historical 2026-10 SVG wording in
`docs/PRD.md`. The rest of the document remains in force.

Considered options: (a) evolve the server-drawn SVG and add the interaction with
Alpine - rejected as the primary direction because every new chart would
reimplement tooltips, scales, legends, responsive behavior and label collision
handling, which is precisely the maintenance debt the business wants to avoid;
its zero-byte advantage was not enough to outweigh that. (b) uPlot - rejected:
at 52,938 bytes raw it is about a quarter of Chart.js, but it ships no tooltip
and no axis-label collision handling, and its advantage (very large time series)
is irrelevant for 31 daily points; the project would write back the interaction
layer it is trying to stop maintaining. (c) Load Chart.js globally in
`base.html` - rejected: every Vendor phone would download and parse the library
for a screen it cannot see, and the shell would acquire a dependency unrelated
to its own job. (d) Force the dashboard to load as a full document with
`hx-boost="false"` so a `extra_head` bundle is available - rejected: it breaks
the shell's navigation contract for the screen the Administrator visits most and
does not solve the lifecycle problem. (e) ECharts or ApexCharts - rejected:
about 60 MB and 30 MB unpacked respectively (and a license that needs legal
review in ApexCharts' case) for a 31-point bar chart. (f) A server-rendered PNG
or SVG image - rejected: no interaction, no exact readout beyond the table, and
it would need a rasterization dependency. (g) Keep the SVG and add only a
table - rejected: the table already exists; the business asked for a
consultable chart, not a different table. (h) A global
`window.__trendChart` - rejected: it couples the lifetime of one chart to a
module-level variable and does not extend to a second chart; the per-element
lookup and the HTMX cleanup do.

Provenance: this decision records the 2026-11-18 evaluation requested by the
product owner.

Consequences: a new vendored asset and its provenance files; a new small helper
in `static/js/`; a new chart partial and a JSON payload in `reports`; a
`count` field on `DailyBucket` and its tests; the replacement of the
no-canvas/no-script test; updates to `docs/ui-specs/dashboard-admin.md`,
`AGENTS.md`, `CONTEXT.md`, `README.md` and the dated amendments in
`docs/PRD.md`; no change to the permission catalog, models, migrations,
endpoints or the query budget. The existing server-side
trend geometry (`apps/reports/templatetags/trend.py`) is retired with the SVG.
The compression recommendation remains a separate infrastructure task; until
`config.settings.prod` exists and the runtime entrypoint is fixed, no production
compression claim is made.

Risks and review triggers: a Chart.js major release, or a change to
`Chart.getChart`, is reviewed in the helper before upgrading; if a second chart
needs shared axes, tooltip or label configuration, the shared part is extracted
then, with two real cases, not before; browser acceptance still checks the
external tooltip's edges, but its containment is structural (the box is DOM,
not canvas paint), so an observed clip is a bug in the clamp rather than a
reason to redesign the chart; if the accessibility of the canvas is judged
insufficient, the table remains the authority and the chart is treated as a
visual enhancement;
if the comparison with the previous period is approved, it is added as a second
dataset and a second series in the payload, not as a new chart component.
