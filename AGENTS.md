# SnackSales - Engineering Guidelines (AGENTS.md)

> This document is the primary contributor and agent reference for SnackSales.
> The product specification lives in `docs/PRD.md`. The ubiquitous language
> lives in `CONTEXT.md`. Architectural decisions live in `docs/adr/`.
> The MVP implementation spec (user stories, concrete implementation and
> testing decisions) lives in `docs/spec-mvp.md`.
> When this document conflicts with an ADR, the ADR takes precedence.
> When this document conflicts with `docs/PRD.md` on a business rule,
> `docs/PRD.md` takes precedence.
> When this document conflicts with `docs/spec-mvp.md` on an implementation
> detail already decided there (stack, data model, permission catalog,
> out-of-scope items), `docs/spec-mvp.md` takes precedence and this file
> should be updated to match rather than silently diverge.
>
> **Approved exception (2026-11-15):** for the company identity capability,
> `docs/ui-specs/company-identity.md` and ADR 0019 are the authority.
> `docs/spec-mvp.md` is kept as the historical record; it is not rewritten for
> that capability, and later decisions are appended as dated notes.
>
> **Approved exception (2026-11-18):** for the Administrator dashboard daily
> trend, ADR 0020 and `docs/ui-specs/dashboard-admin.md` are the authority.
> `docs/spec-mvp.md` is kept as the historical record; it is not rewritten for
> that capability, and later decisions are appended as dated notes. The
> library-free statements in the 2026-10 dashboard extension are historical and
> do not govern this screen.
>
> **Approved exception (2026-11-23):** for the Site icon and the error/session
> surfaces, ADR 0022 and `docs/ui-specs/error-pages.md` are the authority, with
> `docs/ui-specs/company-identity.md` governing the site-icon extension.
> `docs/spec-mvp.md` is kept as the historical record and only receives dated
> notes. The 403/404 policy, the 405 framework response, the media/proxy
> exclusions and the Group 3 gaps remain as decided there and are not reopened
> by this file.

---

## 1. Project Overview

SnackSales is a **sales management system for a small snack-distribution business**
(currently potato chips). Vendors visit small stores ("mom-and-pop" shops, food
stalls) on a route, sell on the spot, and collect payment immediately. The system
digitizes that flow: client and product management, per-client price lists,
sale registration from a mobile browser, and an internally-generated digital
receipt that becomes the single source of truth for the business's accounting.

**What SnackSales is not (MVP):**
- Not a fiscal/electronic invoicing system (no DIAN integration, no tax numbering).
- Not a production management system. Central per-product stock
  control (balance + immutable movement ledger) was added to MVP scope by
  dated amendment (ADR 0016, approved 2026-10; models, schema, permission
  catalog, the activation/deactivation/reactivation cycle and the manual
  physical operations - entries, losses, corrections - shipped, the
  remaining tickets landing incrementally);
  stock by location/vehicle/vendor, reservations and demand forecasting
  remain out of scope.
- Not an offline-first application (connectivity is assumed to always be available).
- Not a multi-tenant SaaS (single business, single deployment, for now).

Full functional scope, business rules, and acceptance criteria live in
`docs/PRD.md`; concrete implementation decisions and the full user-story
backlog live in `docs/spec-mvp.md`. This file does not duplicate them - it
explains how to build the system correctly.

**Distinct presentation surfaces, by design:**
- **Administrator CRUD for Clients** (the "Gestión de clientes" module:
  `customers:admin_list` and its detail/create/update screens, plus the
  `customers:toggle_status` state-change modal) is built with **custom
  Django Templates + HTMX** inside the Application Shell (ADR 0007).
- **Administrator CRUD for Products** (the "Gestión de productos" module:
  `products:admin_list` and its detail/create/update screens, the
  `products:toggle_status` endpoint, and the shared confirmation component
  generalized out of the Clients-only modal) is built with **custom
  Django Templates + HTMX** inside the Application Shell (ADR 0008). The
  Vendor read-only catalog (`products:list`) is a separate surface: since
  UIX-034 (2026-11) each row is a compact media object with the Product
  photo or the shared inline SVG placeholder, name, optional code and
  description, and still never renders prices.
- **Administrator CRUD for Price Lists** (the "Gestión de listas de precios"
  module: `pricing:admin_list`, `pricing:detail`, `pricing:create`,
  `pricing:update`, `pricing:manage_items`, and the `pricing:toggle_status`
  / `pricing:set_default` endpoints) is built the same way inside the
  Application Shell (ADR 0009) - the third module to leave Django Admin. It
  consumes `apps/pricing/services.py` as the authority; the screens never
  reimplement a lifecycle, quota or default-list rule. `PriceListAdmin`
  remains registered as the technical-superuser-only surface (ADR 0014).
- **Administrator CRUD for Users** (the "Gestión de usuarios" module:
  `accounts:users_list` and its detail/create/update/activation screens, the
  `accounts:users_toggle_status` endpoint, and the redesigned
  `accounts:user_permissions` toggle screen) is built the same way inside the
  Application Shell - the fourth module to leave Django Admin. It consumes
  `apps/accounts/services.py` and `apps/accounts/permissions.py` as the
  authority; the screens never reimplement a derived status, the invitation
  or the effective-permission rule. The permission screen renders exactly the
  six `Usuario general` baseline permissions as revoke/restore toggles (no
  `grant`, no global Save). `UserAdmin` remains registered as the
  technical-superuser-only surface (ADR 0014).
- **Administrator query of the AuditLog** (the "Auditoría" module:
  `audit:list` and its read-only in-shell table) is built the same way
  inside the Application Shell - the fifth and final module to leave Django
  Admin. It consumes the immutable `AuditLog` (ADR 0002) and
  `AuditLog.Action` as the authority; the screen never writes an audit row,
  reclassifies history, or reimplements a rule. Its module filter presents
  six surfaces, including "Empresa" for the company identity's
  `company.companylogo` rows: those resolve to "Identidad de la empresa"
  with a link only for an actor holding `company.manage_logo`, and a logo
  change reads "Logo actualizado" / "Logo eliminado" instead of the stored
  `vN` token, a file name or a path (ADR 0019). The identity's link bypasses
  boosted navigation (`hx-boost="false"`) because the Empresa page owns its
  Cropper `<head>` bundle, and a fabricated id falls back to its UUID.
  `AuditLogAdmin` remains
  registered as a read-only technical-superuser-only surface (ADR 0014).
- **The self-service "Mi perfil" screen** (`accounts:my_profile`, ADR 0013) is
  built with custom Django Templates inside the Application Shell. Unlike the
  five modules above, it is not a module leaving Django Admin: it is a new
  self-service surface. It is a capability of every active account, not a
  catalogued permission - it adds no codename, no role gate and no entry to
  `sidebar_groups_for`. A User edits only their own first name and last name
  (through `update_own_profile`, which never changes email, `is_staff`,
  `is_superuser`, groups or permissions) and rotates their own password in
  session; each real change is audited once under `USER_UPDATED`. `UserAdmin`
  stays registered; its Admin access follows the superuser-only boundary
  (ADR 0014). Since UIX-124 (2026-11-21) the password card uses the shared
  required marker, bullet-list requirements and Nueva-before-Confirmar order,
  every acknowledgement renders through the transient banner, and an identity
  submission with no real change answers an informational message instead of
  a success. Since UIX-125 (2026-11-21) both cards also preserve the vertical
  scroll position across their submissions: the forms use
  `hx-swap="outerHTML show:none"`, and `components/profile_scroll.html` stores
  `profile_scroll_y` in `sessionStorage`, restores it instantly on
  `DOMContentLoaded`/`htmx:afterSwap` and removes it immediately. Since UIX-126
  the password rules are an always-visible independent block, a field shows
  only its first validator message, and the browser keeps the New/Confirm
  draft in memory after a validation error. Specification:
  `docs/ui-specs/my-profile.md`.
- **Django Admin is a technical-superuser-only surface** (ADR 0014): it
  remains registered for the catalog models (Users, Clients, Products, Price
  lists) and the read-only AuditLog, but only the technical superuser
  (`is_active` and `is_superuser`) may reach it. The business roles work
  exclusively in the Application Shell. This is a deliberate scope decision
  (`docs/spec-mvp.md`), not a shortcut - the custom screens exist where the
  interaction model requires them, and the Admin surfaces are retained as the
  operational console the superuser still needs.
- **Company identity administration** (ADR 0019, approved 2026-11-15) is a
  custom in-shell page at `company:identity` (`/empresa/`), plus the
  read-only identity shown by the shell, the public authentication pages and
  the receipt. The commercial name is deployment configuration
  (`COMPANY_NAME`), not an editable field; the logo is a singleton managed by
  `company.manage_logo` through `apps/company/services.py`. The page is not a
  Django Admin module and `CompanyLogo` is deliberately not registered in
  Admin. **Ticket 01 shipped (2026-11-15):** the commercial name, its startup
  normalization, the `company_identity()` composition point and the visible
  identity surfaces. **Ticket 02 shipped (2026-11-16):** the `CompanyLogo`
  fixed-UUID singleton and `CompanyLogoVersion` metadata, the
  `company.manage_logo` catalog entry (32/28), the one-write-path
  `set_company_logo` service with its storage/database failure contracts, the
  public versioned display/small view and the protected master, the
  retention-bounded cache, the `COMPANY_LOGO_UPDATED` audit rows, and the
  sidebar/login logo-or-initial rendering. `company_identity()` now pays one
  singleton read per render, so the dashboard full GET budget is 14. **Ticket
  03 shipped (2026-11-16):** the full in-shell Empresa page (`company:identity`
  and its ADMINISTRACIÓN entry), the read-only name, the no-logo/current-logo
  states, the local Cropper 2.3.1 raster editor with its fixed square
  selection, image move/zoom keyboard and buttons, explicit teardown,
  browser-only raster-quality guidance, and the HTMX/no-JS save contract that
  preserves the stored shape (circular while no logo exists). **Ticket 04
  shipped (2026-11-16):** the three-shape selector with its live previews, the
  shape-only save that regenerates display/small from the stored master
  (`change_company_logo_shape`) under a locked `expected_version` check, the
  version-conflict feedback with the current identity and a full reload, the
  last-saved-wins image replacement, and `remove_company_logo` behind the
  shared confirmation dialog (`company:remove_logo`) returning to the circular
  initial without deleting retained versions or files. **Ticket 05 shipped
  (2026-11-16):** the shared receipt identity header (current logo at 24 mm
  print / 64 px screen, name, number and date in one right-hand block, no
  duplicate number/date rows, "Cliente:" client row, and the name alone
  without a logo) across the four receipt surfaces named by the spec (the
  confirmation-result screen reuses the same body). **Ticket 06 shipped
  (2026-11-16):** the 395-day prune scheduled on commit after a successful save
  or removal (`apps/company/pruning.py`), and the manual
  `cleanup_company_logo_orphans` command with `--dry-run` and its fail-safe
  storage/reference checks. **Ticket 07 shipped (2026-11-16):** the browser
  accepts SVG in the Empresa file picker, parses it as XML, rejects active
  structure/external references/limits, serializes the validated DOM and
  rasterizes that result to a 1024 square PNG with honest quality copy; the
  original SVG never reaches the server. **Ticket 08 shipped (2026-11-16):**
  the Auditoría module filter presents "Empresa", resolves
  `company.companylogo` to "Identidad de la empresa" with a link only for
  `company.manage_logo`, states a logo change as "Logo actualizado" / "Logo
  eliminado" without tokens, paths or file names, and keeps the readable
  before/after shape names and one row per changed field. Specification:
  `docs/ui-specs/company-identity.md`.
- **Site icon and error surfaces** (ADR 0022, approved 2026-11-23) extend the
  identity and the shell without creating a second logo or a second
  architecture. The **Site icon** is derived from the stored logo master as a
  32 PNG, a 16/32/48 ICO and a 180 Apple Touch icon; without a logo it is a
  monogram of the Company name, with a static fallback per variant. It is
  written by the logo's existing write path, versioned for normal pages,
  served by a stable public route for error pages and `/favicon.ico`, and
  completed for existing logos by an idempotent backfill. Its ETag is the full
  SHA-256 of the exact bytes plus the representation state; a 304 is only
  returned when the current representation is identical, and a fallback caused
  by a database or storage error is `no-store`. **Ticket 03 shipped
  (2026-11-24):** `company:site_icon_current`
  (`/empresa/icono/actual/<variant>/`) serves the current stored Site icon,
  the generated monogram when there is no logo or only a legacy logo, and the
  committed static fallback (`static/company/site-icon/`) on a database,
  storage or FreeType/Pillow failure; `company:favicon_ico` (`/favicon.ico`)
  serves the current ICO directly with no redirect. The precedence
  (logo → monogram → fallback) lives in `apps/company/site_icon_serving.py`;
  the stable route reads the singleton once, never the master and never the
  logo storage for the fallback; a missing static asset answers `404
  no-store`. `logo` and
  `monogram` use `no-cache` and may answer `304`; the error fallback uses
  `no-store` and never answers `304`. Both routes join the superuser
  exemption and, since ticket 09 (2026-11-25), the HTMX login-redirect
  exemption. The error pages
  that link the stable route shipped in ticket 06 (2026-11-25; see the
  standalone error-page contract below). `templates/components/site_icons.html`
  composes its hrefs from `CompanyIdentity` (versioned URLs or the stable
  route) so the tab is never blank. **Ticket 05 shipped (2026-11-24):** the
  Empresa page previews the current Site icon at 16 and 32 px inside its
  existing preview card, using the same live crop `dataURL` as the shape cards;
  without a logo, or with a legacy logo, the stable route shows the monogram.
  Cancel, a rejected file and a reset restore the stored representation, and
  the "Logo actual" summary keeps the persisted identity. No second form, save
  endpoint or permission is added. **Ticket 06 shipped (2026-11-25):** the
  first half of the error capability is live: `apps/company/static_identity.py`
  composes the commercial name and initial from configuration without models
  or the ORM, `config/error_pages.py` renders the standalone 400/403/404 pages
  from `templates/errors/error_page.html` with a plain context and no
  `request`, and `config/urls.py` wires the three handlers. The pages use the
  approved Spanish copy, one `h1`, one "Ir al inicio" action to `/`,
  `lang="es"`, `noindex`, AA contrast, visible focus, 44 px targets and the
  stable Site icon route plus `/favicon.ico`; they contain no shell, Tailwind,
  Flowbite, Alpine, HTMX, CDN or logo image. The 403 handler serves only
  Django's `PermissionDenied` flow (direct `HttpResponseForbidden` responses
  stay untouched), the 404 is neutral for any `Http404`, and `DEBUG=True`
  keeps the framework's technical pages. **Ticket 07 shipped (2026-11-25):**
  `config/error_pages.py` adds the 500 copy and `server_error`,
  `config/urls.py` wires `handler500`, and the handler renders the same
  standalone document with the static identity and stable Site icon route while
  answering both Django call shapes. An inline fallback
  (`SERVER_ERROR_FALLBACK_HTML`) with no template loader, URL resolver or ORM
  answers when the template or the URLconf fails, and Django keeps logging the
  original exception. **Ticket 08 shipped (2026-11-25):**
  `CSRF_FAILURE_VIEW = "config.error_pages.csrf_failure"` renders the same
  standalone document with the approved expired-session/form copy ("Tu sesión
  o el formulario venció" / "Recarga la página e intenta de nuevo."), discards
  Django's technical `reason`, performs no query and returns a real 403; an
  htmx rejection adds `X-CSRF-Failed: 1` while a native one does not. It has no
  `DEBUG` branch: Django has no separate technical CSRF page, so the approved
  reason-free page is used in every mode. The error
  capability adds
  custom 400/403/404/500 pages plus the CSRF failure view, standalone Spanish
  pages rendered
  without `request` so the company context processor and the ORM never run,
  a stable favicon for those pages, and the minimal HTMX last-resort layer
  shipped with ticket 10. It also adds the `/` redirect to
  `accounts:dashboard`, the `HtmxLoginRedirectMiddleware` (`200 + HX-Redirect`
  to the login), and
  `LOGIN_URL = "accounts:login"`. The 403/404 policy is unchanged: direct
  `HttpResponseForbidden` responses are not normalized, 404 remains neutral
  and 403 remains 403. The 405 keeps the framework response. The authority is
  ADR 0022, `docs/ui-specs/error-pages.md` and
  `docs/ui-specs/company-identity.md`. Product media serving, proxy
  502/503/504/413 pages and the Group 3 gaps (silent 4xx flows,
  `StockContentionError`, terminal fetch timeout) remain separate work.
  **Ticket 09 shipped (2026-11-25):** `HtmxLoginRedirectMiddleware` answers an
  anonymous htmx request to a non-exempt view with `200`, `HX-Redirect` to
  `accounts:login` and `Cache-Control: no-store`, before the view runs; native
  requests keep their `302` and an expired-session POST leaves no side effect.
  Its public exemptions are shared with the superuser boundary, plus the
  `admin` namespace, static assets and the media prefix in `DEBUG`; the
  protected brand routes (`company:logo_master`, `company:identity`) and the
  business routes are not exempt. A session that still carries
  `_auth_user_id` earns the approved "Tu sesión expiró..." notice on the login
  page, which renders warnings in amber and waits for the user; a first
  anonymous request does not invent it. **Ticket 10 shipped (2026-11-25):**
  `templates/components/htmx_error_layer.html`, included once by
  `templates/base.html` outside `#main-content`, is the minimal global HTMX
  layer: a page-level GET with 4xx/5xx navigates to `xhr.responseURL`; a
  fragment 4xx keeps its flow contract; a fragment 5xx or a network failure
  (`sendError`/`timeout`) shows one non-blocking notice with "Recargar" and
  "Cerrar"; a CSRF response marked `X-CSRF-Failed: 1` reloads. The notice is
  one reused node (`role="alert"`, `aria-live="assertive"`) and is moved inside
  the confirmation dialog panel while that dialog is open so `x-trap.inert`
  cannot make it inert. "Recargar" is an explicit
  `window.location.reload()` and never repeats the POST. A successful request
  hides only the network notice. `htmx.config.responseHandling` is untouched
  and the existing loading bar is the only bar. See
  `docs/ui-specs/error-pages.md` section 7 and
  `tests/test_htmx_error_layer.py`.
- **The Vendor operational workspace, the sales flow, the Vendor read-only
  surfaces (cartera de clientes, product catalog), the Administrator
  dashboard, and the Administrator sale list/detail views** are the parts
  of the system with **custom Django Templates + HTMX**, because they need
  an interaction model (mobile-first, price resolution, running totals,
  role-aware navigation) Django Admin cannot express. The dashboard's daily
  trend draws with the vendored Chart.js 4.6.1 runtime (ADR 0020; tickets 02-05
  shipped 2026-11-18 - asset, synchronous helper, server-built payload, chart
  lifecycle, fixed bar selection, announced readout, per-day links, permanent
  maximum/last/selected labels, the visually hidden maximum/last summary,
  reduced motion, the mobile refinements and the no-JavaScript/failed-load
  degradation; UIX-105 (2026-11-18) homogenized the screen's white cards,
  reduced the cancelled-Sales caveat to one legend and added the chart's
  hover/cursor affordance; UIX-106 (2026-11-19) widened the desktop container
  to `max-w-6xl`, paired the rankings and the operational summaries from
  `lg`, and moved the module grid to mobile only; BUG-107/UIX-107 (2026-11-19)
  gave the KPI variations their semantic colours, reduced the no-previous-data
  state to one sentence with no signed delta, added the average card's own
  comparison line, right-aligned the rankings' numeric columns and made the
  screen re-render on Back/Forward instead of restoring a stale chart
  snapshot; BUG-109/UIX-109 then purged the dashboard's legacy history entries
  and adopted the fresh response's page/nav attributes on a cache miss, so
  Back never wears the previous section's header; UIX-110 (2026-11-19) keeps
  the chart and readout mounted across a period change and raises the dashboard
  card border to `gray-300`; BUG-110/UIX-116 (2026-11-20) makes that in-place
  update atomic and animation-free (`chart.update('none')`) and reserves the
  chart's height while the runtime loads; BUG-111/UIX-117 moves the
  no-JavaScript hiding to the shell's `html:not(.js)` rule because an htmx
  template parse turned a `<noscript><style>` into a live stylesheet;
  BUG-112/UIX-118 (2026-11-20) replaces the whole-content period swap and its
  `hx-preserve` canvas move with an Administrator-only period fragment that
  swaps only the summary, rankings and trend data, keeping the chart card and
  its instance static; BUG-113/UIX-119 opts the dashboard root out of browser
  scroll anchoring so the first period change after an arrival keeps the page
  at the top; the
  browser acceptance pass
  ran on 2026-11-18 and its evidence is recorded in
  `docs/ui-specs/dashboard-admin.md`);
  the rest of the screen remains server-rendered.
  All these screens
  share a persistent **Application Shell** (`templates/base.html`):
   sidebar + header + `#main-content`, defined in ADR 0006. Django Admin
   (the technical-superuser console and the read-only audit log)
   remains a separate
   system with its own shell; the transition between SnackSales and Admin
   is an intentional full-navigation seam. Client management migrated out
   of Admin first (ADR 0007), then Product management (ADR 0008), then
   price list management (ADR 0009), then User management, and finally the
   read-only audit query (ADR 0012); Django Admin remains the
   technical-superuser-only console (ADR 0014).

---

## 2. Product Context

Two business roles operate the system, alongside one technical account:

- **Technical superuser**: a deployment-operations account, **not** a business
  role. It is the only principal that reaches Django Admin (`/admin/`) and
  requires `is_active=True` **and** `is_superuser=True` - `is_staff` alone is
  not sufficient. It does not use the business UI: the shell routes deny it
  (`302` to `/admin/` for `GET`/`HEAD`, `403` otherwise). See ADR 0014 and
  `CONTEXT.md`.
- **Administrator**: business control - manages users, clients, products,
  price lists, the company logo, permissions, and reviews all sales and audit
  history, entirely through the Application Shell surfaces. It does **not**
  reach Django Admin, which is reserved for the technical superuser.
- **Vendor**: registers sales in the field from a phone, and can modify or
  cancel only the sales they themselves registered.

The visible commercial identity is the **Company identity**: a company name
configured per deployment (`COMPANY_NAME`, default `Snacksales`; the current
business uses `Snacho's`) and an optional global logo managed by an authorized
Administrator. `SnackSales` is the technical project name and must not be
rendered as the commercial identity. The identity is not frozen per Sale: a
receipt shows the identity current at render time, while the Client, Vendor and
Product snapshots remain frozen (ADR 0010 / ADR 0019).

The core business object is the **Sale**: always tied to a registered Client,
paid immediately, confirmed with no draft stage, and always accompanied by a
**Receipt** generated atomically in the same transaction. Prices are resolved
per Client through a **PriceList** (with a mandatory default list as fallback).
See `CONTEXT.md` for the full glossary and `docs/PRD.md` Section 10 for the
conceptual domain model.

**Language split (`docs/spec-mvp.md`, Implementation Decisions):** code
(models, services, variables, enums) is written in English per `CONTEXT.md`;
everything user-facing (templates, form labels, validation messages, Django
Admin labels) is written in Spanish. Do not translate domain terms into
Spanish in code, and do not leave English text in a screen a Vendor or
Administrator will read.

A `User` who can register sales (a `Vendor`) must have `first_name` and
`last_name` populated - they are displayed on the `Receipt` (`docs/PRD.md`
FR-019 / `spec-mvp.md` user story 53) and cannot be blank for that role.

---

## 3. Architecture

### Style

SnackSales is a **Django monolith** rendered server-side with **Django
Templates + HTMX + Alpine.js + Tailwind CSS** (see ADR 0004). There is no
REST API in the MVP. This is a deliberate simplicity choice appropriate to
the team size (single junior backend developer) and the business scale
(low hundreds of clients, under 30 users) - not a limitation to work around.

Architectural rules in this document are interpreted by responsibility,
not by mechanical call-site matching - but "responsibility" is not a
license to override the concrete test already given in Section 3
("does this encode a business rule?"). When a case is genuinely
ambiguous, ask which layer owns the *decision*, not just which layer
happens to run the code, and prefer the more conservative answer over
one that conveniently avoids writing a service.

Views may call Application Services and consume their results directly
in a template - that is the whole point of the layer. The restriction
has never been "views can't call services," it's "views can't
reimplement what a service already decides."

Services must remain unaware of HTTP, templates, and rendering. Nothing
in this codebase currently requires a service to trigger a presentation
concern mid-transaction (Receipt generation, ADR 0003, only persists a
row atomically - the HTML itself renders later, at read time, via a
normal view, reading the frozen `Sale`/`SaleItem` values per ADR 0010;
there is no `Receipt.html_content` column and no `render_snapshot`
callable). If a future requirement genuinely needs a service to
invoke a presentation-layer concern to preserve a transaction boundary,
inject a narrowly-typed callable at the call site rather than importing
Django's template engine or HttpResponse into the service module - but
treat that as a decision to make when the need actually appears, not a
pattern to build in preemptively.

### Layer Model

```
HTTP Request
      │
      ▼
Presentation Layer (Views, Forms, Templates, HTMX fragments)
      │  simple read-only ORM queries allowed here; writes and
      │  business-rule reads (e.g. price resolution) go through Services
      ▼
Application Layer (Services - use cases, business rules)
      │  ORM calls only
      ▼
Persistence Layer (Django Models / ORM)
      │
      ▼
PostgreSQL
```

The dependency graph is strictly unidirectional. No layer bypasses another.

### Layer Responsibilities

**Presentation Layer** - Views, Forms, Templates, **and Django Admin**
(`admin.py` per app). Django Admin is a second presentation entry point for
the technical superuser's operations (`docs/spec-mvp.md`, ADR 0014), not a
bypass of the layers below.
- Parse the request, validate form input via Django Forms (or `ModelAdmin`
  forms), call a service, render a template, HTMX fragment, or the Admin's
  own change form.
- **Simple read-only ORM queries are allowed directly in views** - a list
  or detail view doing `Sale.objects.filter(...).select_related("client",
  "vendor")` is idiomatic Django, not a layering violation. Requiring a
  service wrapper around a plain filtered `SELECT` is boilerplate with no
  benefit. Use `select_related`/`prefetch_related` in the view itself to
  avoid N+1 queries.
- **The line is business rules, not reads vs. writes.** A query counts as
  "simple" only if it does not encode a business rule - `resolve_price`
  (client list → default list → unavailable) is business logic even
  though it only reads, and must stay in `apps/pricing/services.py`.
  If you find yourself writing `if`/`else` business logic around a
  queryset in a view to decide what's shown or allowed, that decision
  belongs in a service, not the view.
- Must not: perform multi-step ORM **writes**, resolve prices, or decide
  sale state transitions directly.
- **Critical:** `ModelAdmin.save_model`/`delete_model` must call the
  corresponding `services.py` function for any entity with business rules
  or audit requirements (`Client`, `Product`, `PriceList`, `PriceListItem`,
  `User` deactivation, permission changes). Django Admin's default
  `obj.save()` bypasses both business-rule enforcement and the semantic
  `AuditLog` actions (`PRICE_CHANGED`, `USER_DEACTIVATED`,
  `PERMISSION_CHANGED`) required by `docs/spec-mvp.md`. Plain read-only
  Admin views (e.g. `AuditLog` browsing) are the one place where no
  service call is needed, since there is nothing to write.

**Application Layer** - `services.py` per app.
- Implement use cases (`register_sale`, `cancel_sale`, `resolve_price`,
  `assign_price_list`, `deactivate_client`, ...), enforce business rules
  from `docs/PRD.md` Sections 7-8, coordinate multiple model writes inside a
  transaction, and raise domain exceptions.
- Must not: import anything from `django.http` (`HttpRequest`, `HttpResponse`),
  know about HTMX headers, or render templates. Services never know HTTP exists.
- Domain services that emit audit records accept an `actor: User | None = None`
  keyword argument (per `docs/spec-mvp.md` Audit system); the actor is recorded
  as `AuditLog.user`. For sales services, the actor is the registering Vendor
  (e.g., `register_sale(actor: User, ...)`, `modify_sale(actor: User, ...)`,
  `cancel_sale(actor: User, ...)`).

**Persistence Layer** - Django Models.
- Define fields, constraints, indexes, and `Meta` options (including custom
  `Permission`s where relevant, see Section 10).
- Models may contain small, self-contained invariants (e.g. a `clean()`
  validating a non-negative price) but not multi-entity orchestration -
  that belongs in services.

### Dependency Rules

| Layer | May import | Must not import |
|---|---|---|
| Views | Application Services, Forms, simple read-only ORM queries (`filter`, `get`, `select_related`, `prefetch_related`) | ORM **writes**, business-rule reads (e.g. price resolution), HTMX-unaware logic duplication |
| Forms | Django forms, Python stdlib | Application Services (Forms validate shape, not business rules) |
| Services | Models, other Services, domain exceptions | `django.http`, `django_htmx`, templates |
| Models | Django ORM, Python stdlib | Services, Views |

### Why not DRF

Business logic lives in `services.py`, decoupled from the HTTP layer. If a
mobile app, public API, or the long-term commercialization vision (`docs/PRD.md`
Section 22) ever requires one, DRF views/serializers can be added later that
call the *same* services - without moving business logic out of the service
layer first. This is the symmetric cost the team accepted deliberately.

### Deployment Topology and Operations

Production is one Docker Compose stack with a fixed, fail-closed topology.
These are durable conventions, not a one-off checklist. Final domain/TLS,
provider and key-custody choices remain pending in Section 21; the prepared
stack is not a finished deployment.

- **Caddy is the only public service.** It publishes
  `CADDY_HTTP_PORT`/`CADDY_HTTPS_PORT` (80/443 by default; 8080/8443 for the
  local production-like stack) and reverse-proxies to `api:8000`. The API
  never publishes a host port; it only `expose`s 8000 on the `edge` and
  `backend` networks. `db` joins only the internal `backend` network, so it is
  unreachable from the host and from the proxy.
- **Site identity is configuration.** `CADDY_SITE_ADDRESS` carries either an
  `http://` address for local HTTP or a bare hostname for automatic HTTPS. Do
  not hardcode a domain or a certificate path. Caddy's ACME email is optional
  and deliberately not templated: an empty `email` directive is invalid; add it
  to the Caddyfile's global block when a deployment wants renewal notices.
- **State lives in named volumes.** `prod_postgres_data`, `prod_media_data`,
  `prod_caddy_data` and `prod_caddy_config` survive container recreation;
  certificates and ACME state are not rebuilt. Static files are baked into the
  image (compiled Tailwind plus `collectstatic`) and are never a runtime
  volume.
- **Proxy trust is explicit.** Behind Caddy with HTTPS, the deployment sets
  `HTTPS_ENABLED=True`, `TRUST_X_FORWARDED_PROTO=True`,
  `CSRF_TRUSTED_ORIGINS=https://...` and `SECURE_HSTS_SECONDS > 0`.
  `SECURE_HSTS_INCLUDE_SUBDOMAINS` and `SECURE_HSTS_PRELOAD` remain deliberate
  future decisions; never enable preload silently. The time-zone contract in
  Section 21 is part of this boundary.
- **Health is split.** `/health/` is process liveness and never queries the
  database; it is the Docker healthcheck, so a PostgreSQL outage must not
  restart the API. `/health/db/` is readiness and answers `503` when a trivial
  query fails. The endpoint contract is in Section 9.
- **Product media is a gated view, not a media server.** The authenticated
  `product_photo` route is the only `/media/` surface in production; it serves
  only names owned by a `Product.photo` row and never the company logo. The
  permission and path rules are in Section 9. Gunicorn serves the bytes, so
  object storage or `X-Accel-Redirect` remain future scaling decisions.
- **Backups are host-side and provider-agnostic.** `ops/backup/` writes
  encrypted `pg_dump` and media runs to `BACKUP_DIR` outside the stack; the
  application mounts neither the directory nor a credential. The host user
  executing `backup.sh` owns retention; the off-host copy must use a credential
  that cannot delete or overwrite existing runs (verify the provider's actual
  immutability, never assume it). A run is valid only after its artifacts,
  checksums and manifest verify, and `.last_success` is written last.
  `QUIESCE=1` is the only coherent database-plus-media snapshot; without it the
  pair can skew by seconds. Restores default to a new database and an empty
  media target; restoring over the live database needs an explicit, separate
  opt-in. Details: `ops/backup/README.md`.
- **Logs rotate at the Docker boundary.** Every service uses `json-file` with
  `max-size: 10m` and `max-file: 5` (50 MB per service). No external logging
  system is assumed; change the values only with a documented volume or
  retention reason.
- **Build-time assets only.** Tailwind is compiled in the image's `tailwind`
  stage and static files are collected during the build; do not add a runtime
  `collectstatic`, a static volume or a Play CDN tag. HTMX and Alpine remain
  the existing CDN pins. See Section 18.

---

## 4. Domain Modules

| App | Owns | Key rules enforced here |
|---|---|---|
| `accounts` | `User` (custom, `AbstractUser`), Groups (`Administrador`, `Usuario general`), Permission catalog (`permissions.py`), `UserPermissionOverride`, **the post-login role-aware hub** (`DashboardView`, `navigation.py`), **the Administrator-only dashboard period fragment** (`DashboardPeriodsView`, `accounts:dashboard_periods`, BUG-112/UIX-118), **the self-service "Mi perfil" screen** (`accounts:my_profile`, ADR 0013), **and the technical-superuser boundary** (the superuser-only `SnackSalesAdminSite` and the business-route middleware, ADR 0014) | Email login, mandatory name for Vendors, account activation/deactivation, base + individual permissions (effective = group union direct minus revokes), self-service own-profile editing (name/last name + in-session password rotation - a capability of every active account, not a catalogued permission), role-gated Dashboard-vs-Workspace navigation, the in-place period fragment that renders only the OOB summary/rankings/trend data (GET-only, never writes), superuser-only Django Admin and fail-closed denial of the business routes for the superuser |
| `customers` | `Client`, **and the Administrator "Gestión de clientes" screens** (admin list/detail/create/update + the `customers:toggle_status` state-change modal, ADR 0007) | Mandatory `PriceList` assignment, soft deactivation, custom CRUD inside the Application Shell |
| `products` | `Product` | Soft deactivation, no categories/variants, optional photo via `ImageField` |
| `pricing` | `PriceList`, `PriceListItem` (explicit model, not a raw M2M), **and the Administrator "Gestión de listas de precios" screens** (admin list/detail/create/update/price grid + the `pricing:toggle_status` and `pricing:set_default` endpoints, ADR 0009) | One default (fallback) list; unique `(price_list, product)`; soft deactivation + 5-active quota; integer-COP prices; price resolution logic; custom CRUD inside the Application Shell |
| `sales` | `Sale`, `SaleItem`, `Receipt`, `ReceiptSequence`, `SaleConfirmationAttempt`, **the confirmation-attempt flow and its local-recovery integration** (ADR 0017), **and the Administrator's sale list/detail views** (filters by date/client/vendor, per `docs/PRD.md` Section 16) | Sale lifecycle, frozen unit price (including every unit added by a quantity increase), correction-versus-new-unit modification rules (active Product, current price and active Client for increases/additions), atomic receipt generation, modified-receipt indication, Client re-validated at confirmation, confirmation attempt/replay/recovery, cancelled sales read-only, cancellation restitution of the current-generation pending (`sale_cancellation`), atomic and idempotent cancellation |
| `reports` | **Only** the Administrator dashboard **read-only aggregation** - the figures the dashboard renders: cross-domain counts, the dashboard's own sales projections (period summaries, comparison, daily trend, rankings; the sales projections use `active` + `modified` only, so cancelled Sales are excluded) and the inventory stock-health counters | Read-only aggregation across `sales`/`customers`/`products`/`inventory`; no writes; loads once per page view, no auto-refresh. Read queries that exist solely to serve this one transversal view may live here **even when some of their tables belong to a single domain** - that does not authorize `reports` as a generic query repository for screens that have an owning app. The dashboard **page** itself is served by `accounts` (`DashboardView` renders `reports/dashboard.html`), and a period change is served by `DashboardPeriodsView` (`accounts:dashboard_periods`), which renders only the OOB summary/rankings/trend data from the same `dashboard_sections` composition point; `accounts` owns the page's role gate (dashboard vs. workspace) and navigation; `reports` owns the numbers **and** the dashboard's section-authorization composition point (`dashboard_sections(user, period)`): one place that reads the User's effective permissions a single time and decides which section aggregations run at all. That is not a general authorization service - it is the read-side gate of the one view `reports` exists to serve, and it reads the catalog permissions through `apps/accounts/permissions.py` as its only `accounts` dependency. The dashboard's daily trend draws with the vendored Chart.js 4.6.1 (ADR 0020; tickets 02-05 shipped 2026-11-18 - selection, readout, day links, permanent maximum/last/selected labels, the visually hidden maximum/last summary, the mobile/reduced-motion refinements and the no-JavaScript/failed-load degradation; UIX-105 added the homologous white cards, the single "No incluye ventas anuladas" legend and the chart's hover/cursor affordance; BUG-107/UIX-107 gave the KPI variations semantic colours and a single no-previous-data sentence, added the average's own comparison, aligned the rankings' numeric columns and made Back/Forward re-render the screen instead of restoring a stale chart snapshot; UIX-110/UIX-116 keep the chart mounted across a period change and update it in place with `chart.update('none')`, and raise the card border to `gray-300`; BUG-112/UIX-118 replaces the whole-content period swap with the OOB period fragment (`DashboardPeriodsView`), so the chart card and its instance stay static; browser acceptance executed 2026-11-18) from a server-built payload (`apps/reports/chart.py`); `reports` still owns its daily aggregation and the server still owns money/date formatting |
| `audit` | `AuditLog`, **and the read-only "Auditoría" query screen** (`audit:list`, ADR 0012) | Immutable audit trail for sensitive operations, granular per field, plus semantic actions; the module filter's sixth surface "Empresa" resolves the company identity's `company.companylogo` rows to "Identidad de la empresa" with a `company.manage_logo`-gated link and states the logo change safely |
| `company` | `CompanyLogo` (fixed-UUID singleton), `CompanyLogoVersion` (version/token/real file names/`created_at` retention metadata), the `company_identity()` composition point and context processor, the public/master logo views, the in-shell Empresa page with its shape selector, live previews, local Cropper raster editor and browser-only SVG inspection/rasterization, the removal endpoint, the shared receipt identity header, the logo image-processing/retention services, the prune/orphan-cleanup maintenance module and the Site icon backfill maintenance module, and the derived Site icon variants, versioned and stable public routes, monogram, static fallback, ETag/fallback contract and backfill (ADR 0019; tickets 01-08 shipped, the "Empresa" audit module included; ADR 0022 extension, tickets 03-04 shipped 2026-11-24) | One global company identity; name deployment configuration with `COMPANY_NAME`; logo singleton with one write path and no Admin; server-side shape generation and re-encoding; real storage names captured; versioned public URLs with retention-bounded cache; no per-Sale snapshot; one full Empresa page whose editor keeps the cropper and file on a rejected HTMX save; shape-only changes regenerate from the stored master under a locked `expected_version`; removal clears the current fields but never deletes retained versions or files before retention; the 395-day prune runs on commit after a save or removal and keeps a version when a file deletion fails; orphan cleanup is manual, dry-run capable, singleton-locked and refuses unverifiable backends/references; every receipt surface renders the current identity with the logo at 24 mm print / 64 px screen and no duplicate number/date rows; the browser inspects SVG structurally, serializes the validated DOM and rasterizes it to a 1024 square PNG with honest quality copy while the server only validates and re-encodes that PNG; the Auditoría module resolves the identity to "Identidad de la empresa" and states logo changes without internal tokens or file names |
| `inventory` | `StockLevel`, `StockMovement` (the balance + immutable movement ledger of ADR 0016 - **approved 2026-10; models, schema, the activation/deactivation/reactivation cycle, the `inventory.*` catalog permissions, the manual physical operations (`register_entry`, `register_loss`, `register_correction`), the sale-registration stock deduction (`register_sale`), the modification adjustment with the `max(0, min(R, P))` cap and the cancellation restitution (`modify_sale`, `cancel_sale`) and the current-generation sale return (`record_sale_return`, capped by the Sale's pending deduction), the prior-generation return as a commercial-reference entry (`register_entry(origin="sale_return")`, mandatory Sale reference and note, real historical deduction, prior-generation quota) and the counting door (`register_count` individually, `register_batch_counts` as a shelf walk: one transaction per Product, tagged with one operation id, every row classified `applied`/`already_applied`/`conflict`/`error`) and the consistency door (`check_stock_consistency` classifying the balance against the ledger in one lock-free statement, `repair_stock_balance` as the only balance-rewrite path) shipped, ticket 08 being the last of the series**; the single `stock_state`/`with_stock_state` predicate, the Existencias list (`inventory:stocks`) and the `Inventario` sidebar entry shipped with ticket 01 of the inventory-admin UI tracker (2026-11), and the per-product minimum (`set_minimum_level`, its own `STOCK_MINIMUM_LEVEL_CHANGED` audit row and the Configurar row expansion, `inventory:configure`) shipped with ticket 02 of that tracker, and the Entrada and Merma row expansions (`inventory:entry` | `loss`, recording through `register_entry(origin="general")` and `register_loss`) shipped with ticket 03, with UIX-073 retiring the redundant Corrección action while `register_correction` and historical `correction` movements remain in the domain and the read-only ledger, and the individual count page (`inventory:count`: the server balance read at open, the absolute count through `register_count`, the signed previous/count/difference result over a product-bound redirect token, and the per-user, per-product `sessionStorage` draft carrying only the typed quantity and the operation key) shipped with ticket 04, and the Conteo masivo shelf walk (`inventory:batch_count`: one field per Product, one operation key per submission, one transaction per submitted Product through `register_batch_counts`, every row classified, and its Post/Redirect/Get result handoff: a successful POST redirects, the one-shot session result renders the summary and per-row badges, and no browser draft exists) shipped with ticket 05, and the control lifecycle (`inventory:activate` as the page that opens a generation from a physical count, and `inventory:deactivate` as the endpoint the shared confirmation dialog posts to from the Configurar expansion, freezing the balance without deleting the row, its ledger or its minimum and explaining an already-active Product instead of failing) shipped with ticket 06, and integrity (`inventory:integrity` classifying one Product's balance against its ledger inline in the Configurar expansion with exactly one verdict and its two numbers, and `inventory:repair` recomputing a `balance_divergence` from the ledger behind the shared dialog, both per product and never bulk, with the incident verdicts offering no action) shipped with ticket 07, and the read-only ledger (`inventory:movements` for the nine-kind list with its shared date filters and per-Sale link rule, and `inventory:history` for the same columns restricted to one Product and ordered by its own `seq`) shipped with ticket 08, the sidebar alert badge shipped with ticket 09, the dashboard Existencias section (Agotados, Existencia baja and the note of Products with active control, each counter linking to filtered Existencias, one grouped query gated by `inventory.view`, and its two alert counters handed to the sidebar badge so the page pays one inventory read) shipped with ticket 10 of that tracker, and Vendor availability in the sale flow (`available_balances` as the one whole-set read, "Disponible: N" / "Agotado" in the product row, the cart line's physical existence and units still addable, and the confirmation's shortfall rejection) shipped with ticket 11 (`docs/ui-specs/inventory-admin.md`)) | One StockLevel per Product while control is active; balance always equals the sum of movement deltas; append-only ledger (sign = physical change), with the immutability enforced at the model layer like `AuditLog`; control generations (no retroactive movements, reactivation requires a fresh count that bridges the frozen balance); activation/deactivation emit `STOCK_CONTROL_*` audit rows in the same transaction, and entries/losses/corrections emit `STOCK_ENTRY_*`/`STOCK_LOSS_*`/`STOCK_ADJUSTMENT_*` the same way; a current-generation sale return consumes only the Sale's pending deduction, refuses a prior-generation Sale with `PriorGenerationReturnError`, and emits `STOCK_ENTRY_REGISTERED` as its `sale_return` movement; a prior-generation Sale re-enters only through the `sale_return` origin of `register_entry`, as a `receipt` of the current generation carrying the Sale as commercial origin - it never counts as a return, never alters that Sale's pending, and the prior-generation quota (bounded by what the Sale still owes physically) makes double counting impossible; a count (`register_count` individually, `register_batch_counts` per Product) sets the balance to the counted units through a `count_adjustment` movement with the physical sign - a zero delta kept as evidence - and the `(operation_id, product)` uniqueness makes a replay `already_applied` (identical content) or `conflict` (different content) instead of a second movement, one Product's failure classified without rolling back the rows that applied; manual writes Administrator-only via the `inventory.*` catalog permissions; **shipped with ticket 02 (2026-11):** the minimum is product configuration only settable with active control (preserved by deactivation, kept by reactivation, `0` never low, never creates a `StockLevel`) and a minimum change emits `STOCK_MINIMUM_LEVEL_CHANGED` in the same transaction and only on a real change; **shipped with ticket 03 (2026-11):** the Entrada and Merma row expansions call the shipped services (the entry's `general` origin and the dictated negative loss), collapse with the new balance/state/last movement and announce that result, while the Corrección action was retired by UIX-073 (its movement kind and historical rows remain readable); **shipped with ticket 01 (2026-11):** one `stock_state`/`with_stock_state` predicate classifies `uncontrolled`/`out_of_stock`/`low`/`normal` for every surface (templates never compute it) |

**ADR 0022 extension (2026-11-23).** The `company` module also owns the
derived Site icon: its three variants, the versioned and stable public routes,
the full-SHA-256 ETag/fallback contract and the idempotent backfill. The
`accounts` module owns the HTMX login-redirect middleware and the `/` root
redirect; the root URLconf owns the DB-free error handlers and the CSRF failure
view. This is an extension of the existing Company identity and Application
Shell, not a second identity, a second shell or a second permission system.

**Why `reports` shrank:** the original scope ("all read-only sale queries")
put a single-domain concern (filtering `Sale`s) in a separate app purely in
anticipation of future reporting growth - which directly contradicts the
"no speculative abstractions for later" principle in Section 5. The
Administrator's sale list/filter/detail views are just `Sale` reads and
belong in `sales`, next to the model and services they query. `reports`
now exists only for the one view that genuinely cannot belong to a single
app: the dashboard, which aggregates across `sales`, `customers`, `products`
and `inventory` at once. If `reports` ever needs to hold a second cross-domain
view, that's fine; if it only ever holds the dashboard, that's fine too -
what it must not become again is a dumping ground for single-domain reads
that belong elsewhere. (2026-10 clarification: a read query that exists
**only to serve the dashboard** belongs in `reports` even when it touches a
single domain's tables - e.g. the per-vendor and per-product sales
projections of the dashboard scope extension. What remains forbidden is
`reports` becoming a query repository for other screens; those keep their
owning app.)

**Vendor Home (Inicio).** `DashboardView` renders `accounts/workspace.html` for
the non-Administrator branch. The approved screen has three permission-filtered
cards (Nueva venta, Mis ventas and Resumen de hoy) and, when the server Sale Cart
has a selected Client, the contextual «Venta en curso» card inserted before
Nueva venta (UIX-041, amended 2026-11): its Continuar action opens the existing
flow and its Descartar action posts to `sales:discard_cart` behind the shared
confirmation dialog, clearing only the draft and marking the local recovery copy
as spent. UIX-065 guards the other replacement paths: with assembled lines,
Nueva venta (card and sidebar) confirms before starting over, the new-sale card
turns neutral while a draft exists, and the sidebar shows an amber draft dot;
the Registrar screen's "Cambiar" confirms before discarding a cart with lines.
Cartera de clientes and Productos remain in the persistent
sidebar/drawer. The approved personal day summary (`vendor_day_summary`) is a
`sales` read gated by `sales.view_own`, not a `reports` aggregation.
Specification: `docs/ui-specs/vendor-home.md`.

Naming inside code (models, services, variables, templates, commit messages)
follows `CONTEXT.md` strictly - **use `Client`, `Product`, `Sale`, `Receipt`,
`Vendor`, `Administrator`, never their Spanish equivalents in code**, even
though `docs/PRD.md` and product conversations are in Spanish. This is not
stylistic preference; it is the agreed ubiquitous language and prevents
translation drift between docs and code.

---

## 5. Engineering Principles

- **Simplicity over cleverness.** This is a small team, small scale project
  (`docs/PRD.md` Section 17, NFR-007). No distributed architecture, no
  premature multi-tenancy, no speculative abstractions "for later."
- **High cohesion, low coupling.** Each app owns its slice of the domain
  end-to-end (model + service + view + template).
- **Business logic is not optional to isolate.** Every rule in `docs/PRD.md`
  Section 8 (`BR-00x`) must live in a service, not scattered across views
  or templates.
- **Testability drives design**, not the other way around: if a rule is
  hard to test, that is a signal the logic is in the wrong layer.
- **Every ADR is binding** until superseded by a new ADR. Do not silently
  contradict `docs/adr/000X-*.md` in new code.

---

## 6. Backend Guidelines

- Python 3.13+, Django 6.x. Type hints on all public functions/methods
  (see Code Quality, Section 13).
- Services are plain functions or small stateless classes in `services.py`,
  named as use cases: `register_sale(...)`, `cancel_sale(...)`,
  `resolve_price(client, product)`, `deactivate_client(client)`,
  `set_default_pricelist(pricelist)`, `deactivate_pricelist(pricelist)`,
  `activate_pricelist(pricelist)`, `set_company_logo(actor, image, shape)`,
  `change_company_logo_shape(actor, shape, expected_version)`,
  `remove_company_logo(actor)`. (`resolve_price` returns an `int` - the
  peso is the minimum money unit - and is implemented in `apps/pricing`;
  `register_sale`/`cancel_sale` land with the `sales` tickets.)
- Services raise typed domain exceptions (`core/exceptions.py` or
  app-local exceptions); they never construct `HttpResponse` objects.
- Views are thin: parse/validate input via a Django Form, call exactly one
  service method per meaningful action, translate the service's result or
  raised exception into a template render (full page or HTMX fragment).
- Identifiers use **UUIDv7**. Never use auto-increment integer PKs for
  business entities; the `code` field (FR-026) is separate from the `id`
  and remains free-form/optional until a prefix format is defined.

---

## 7. Domain Guidelines

Enforce the invariants from `CONTEXT.md` "Rules" and `docs/PRD.md` Section 10 as
executable checks in services, not as comments:

- A `Client` always has exactly one `PriceList` (never null) - enforced at
  the model level (`on_delete` protection, non-nullable FK) and at creation
  time in the service (default list assigned if none given).
- `SaleItem.unit_price` is frozen at creation and never recalculated from
  `PriceListItem` after the fact (BR-005). On a modification, existing lines
  keep their frozen price for **every** unit, including units added by a
  quantity increase; the current price is only a condition that permits the
  increase. Only newly added lines are priced at the current price (BR-024).
- Corrections are always allowed; additions are not. Keeping, reducing or
  removing a line is permitted even when the Product is inactive, has no
  current price, or the Client is inactive. Increasing an existing line or
  adding a new one requires an active Product, a current resolvable price
  and an active Client. A modification mixing a correction with a
  unit-adding operation is rejected whole when the Client is inactive, with
  no partial writes. A new line whose current price differs from the one
  shown is reconfirmed before saving (BR-024, BR-026).
- A `Sale` freezes the data the Receipt displays at creation time (FR-033 /
  BR-019, ADR 0010): client business name, full name, NIT, address,
  department, municipality, phone, vendor full name, and per line the
  product name and code. Those copies are read-only for the life of the
  Sale - renaming, deactivating or cancelling the source entity never
  rewrites them. There is deliberately no `contact_info` and no PriceList
  snapshot: nothing displays them.
- The **Company identity** is global and current, never part of a `Sale`
  snapshot (ADR 0019). The Receipt shows the identity current at render time,
  including for historical Sales; the Client/Vendor/Product frozen data above
  is unchanged. The commercial name is deployment configuration
  (`COMPANY_NAME`, default `Snacksales`, production `Snacho's`) and the logo
  is an optional singleton managed with `company.manage_logo`. `SnackSales`
  is the technical project name, never the rendered commercial identity.
- The company name is normalized at startup: trimmed, internal spaces
  collapsed, non-empty, single-line, no control characters, at most 60
  characters. An invalid value raises `ImproperlyConfigured`; it never falls
  back silently to an empty header. Templates consume the single
  `company_identity()` composition point, never `settings.COMPANY_NAME`
  directly. The normalizer lives in `apps/company/naming.py`, a leaf module
  with no settings, models or app-registry imports, so
  `config/settings/base.py` can call it before the app registry is ready;
  `apps/company/identity.py` composes the template-facing object and the
  context processor exposes `company`. Ticket 01 composed the identity from
  configuration only; ticket 02 makes the same function read the logo
  singleton once per render (one query per full page), never a second context
  or composition point. The one sanctioned exception is the standalone error
  pages (ADR 0022): they consume `static_company_identity()` under the same
  `company` key so the page renders without the database, while normal pages
  keep `company_identity()` and the same leaf composes the name and initial for
  both.
- The logo is a definitive square crop plus server-generated display and small
  variants. The shape (`square`, `rounded`, `circle`) is applied by the
  server, not by CSS or client-side export. Without a logo the shape is
  `circle`; screen surfaces show the name's initial and documents show only
  the name. The initial is the first alphanumeric character of the name.
- A shape-only change regenerates display/small from the stored master, writes
  the master back under a fresh token so the version is self-contained, audits
  `shape` alone and does nothing (no version, no audit) when the shape is
  unchanged. Its `expected_version` is compared in the service after locking
  the singleton; a stale page is rejected with the current identity instead of
  re-applying the old shape. Replacing the image is last-saved-wins and may
  carry the selected shape. Removal increments the version, clears the current
  fields, returns the shape to `circle` and audits `logo` plus `shape` only
  when it changed; it never deletes retained version rows, files or metadata.
- Logo writes are service-only, permission-gated and audited. `CompanyLogo` is
  never registered in Django Admin. The server never trusts the browser's
  validation: it decodes with Pillow, rejects non-raster/SVG content,
  animation and fully transparent images, normalizes to RGBA, strips metadata
  and re-encodes. SVG is accepted only by the browser picker: it is parsed as
  `image/svg+xml`, rejected when it carries `<!DOCTYPE`/`<!ENTITY`, active
  elements, `on*` attributes, external `href`/`xlink:href`, external CSS
  `url()`/`@import`/`image()`/`image-set()`, `<a href>` or exceeds 5,000
  nodes/20,000 px per `<svg>` element (nested ones included), then the validated
  DOM is serialized and rasterized to a 1024 square PNG. The original SVG is
  never inserted inline, parsed as HTML, stored or served; the server receives
  only the PNG. This browser inspection is a browser defense, not a server
  security guarantee; the limitation is documented in the spec, and since
  UIX-095 the page's user-facing help does not repeat that internal detail.
- A logo change is audited as `COMPANY_LOGO_UPDATED` with one row per changed
  field (`logo`, `shape`), the actor, old/new version or shape label, and no
  image bytes. The company name is not audited because it is a deployment
  operation.
- The company logo cache lifetime is bounded by its retention: the public view
  computes `max-age` from the version's `created_at` and the 395-day retention,
  never advertising more time than the server guarantees. Removing the logo
  clears the current singleton fields but does not delete previous versions
  early; they remain until their retention expires.
- All money on `Sale`/`SaleItem` is integer COP; fractional pesos are
  rejected, never rounded (BR-021). Line quantities are `1..999`
  (`MAX_ITEM_QUANTITY`, BR-022).
- Registering a `Sale` is idempotent (BR-020): `Sale.idempotency_key` is
  nullable and **globally unique**, minted when the session cart is
  persisted, reused on every retry of the same confirmation, and removed
  from the cart when it is cleared (the `SaleConfirmationAttempt` may
  retain it for recovery). A retry returns the existing Sale - it never
  consumes a second receipt number, stock deduction, Receipt or audit row.
  The replay lookup is scoped to the original actor, so a key is never a
  way to read another user's Sale, and changing the selected `Client` mints
  a new key. **A confirmation carrying a key requires a
  `SaleConfirmationAttempt`; `register_sale` locks it before `Client` and
  resolves replay under that lock.** The nested
  `transaction.atomic()` savepoint remains only as a defensive fallback for
  a collision outside the new contract, not as the normal arbiter. Key-less
  calls are limited to tests, seeds and internal automations.
- `Sale.version` starts at 1 and increments on every accepted modification.
  `modify_sale(..., expected_version=...)` compares the target state against
  the row locked `SELECT ... FOR UPDATE` and raises
  `SaleVersionConflictError` if another modification landed first (BR-025);
  re-submitting an unchanged form does not bump it.
- A `Sale` cannot exist without a `Client`.
- A `Product` with no resolvable price for a given `Client` must not be
  offered in that `Client`'s sale flow - this is a `pricing` service
  concern (`resolve_price`, tracked as issue 06), not a template-level
  filter.
- A `Client`'s `nit` and `phone` are optional but, when provided, must be
  valid (BR-017): the `nit`'s Colombian verification digit must match and
  `phone` must be a valid Colombian number. Enforced in `create_client` /
  `update_client` via `apps/customers/validators.py` (`validate_nit`,
  `validate_phone`); the stored `nit` is digit-normalized and the stored
  `phone` is E.164, while `contact_info` stays free text and is never
  phone-validated.
- A `Vendor` may only modify/cancel `Sale`s where they are the registered
  vendor (BR-007) - enforced in the service layer, not only via UI hiding.
- Deactivating a `Product` or `Client` never touches historical `Sale` data.
- `PriceList` deactivation is logical (`is_active`), never a hard delete -
  the row, UUID, items, and history survive (BR-009, `docs/spec-mvp.md` US 70).
- The default `PriceList` is **untouchable**: it can never be deactivated or
  deleted, and only stops being default when explicitly replaced through
  `set_default_pricelist` (FR-028 / BR-013).
- A `PriceList` assigned to one or more `Client`s **cannot be deactivated**;
  the system never reassigns `Client`s automatically (FR-029 / BR-014 / US 72).
- At most **5 active** `PriceList`s may exist at once (the default counts
  toward the cap); the ceiling is enforced under a transaction-scoped
  `pg_advisory_xact_lock` so it holds even under concurrent create/reactivate
  (FR-030 / BR-015 / BR-016 / US 74-75). A deactivated list is simply
  reactivated if a slot is free - inactive lists consume no quota.
- A `Sale` is mutable in place (`active` → `modified` | `cancelled`), per
  ADR 0005 - there is no versioning, no draft state, no limit on the number
  of modifications (BR-008).
- The `Client` is **re-validated as active at confirmation time**, not only
  at selection time - a `Client` deactivated between selection and
  confirmation must block the sale with a clear error, not fail silently
  or succeed with stale data (`docs/spec-mvp.md` user stories 37-38).
- When **modifying** an existing `Sale`, only currently active `Product`s
  may be newly added; a `Product` already in the `Sale` that has since been
  deactivated remains visible as part of that `Sale`'s historical content
  and must not be removed or blocked by the modification flow.
- A `cancelled` `Sale` is **read-only** everywhere it is displayed to a
  `Vendor` - no modification action should be reachable once cancelled.
- A deactivated `Vendor` may finish a sale already in progress in an active
  session, but is blocked starting from their next login attempt - this is
  an accepted, deliberate gap (see Section 10), not a bug. **Observed gap
  (2026-11):** Django's `ModelBackend` stops authenticating an inactive account
  on the next request, so the in-progress sale cannot actually be finished
  through the HTTP views/services; closing that gap requires an authentication
  decision and is out of scope. See Section 10.
- A Product's stock balance equals the sum of its movement deltas at all
  times; the `inventory` ledger is append-only, and a divergent balance is
  repaired only by an explicit, audited recomputation - never automatically
  (ADR 0016, approved 2026-10 - the invariant is enforced by the shipped
  constraints and activation services; the audited repair path is
  `repair_stock_balance`, ticket 08, which refuses a corrupted chain or
  orphaned movements with `StockLedgerCorruptError` rather than pick a
  number).
- Stock movements carry the sign of the physical change and live inside a
  control generation: sales made while control was inactive generate no
  movements, reactivation requires a fresh physical count that bridges the
  frozen balance, and a return linked to a prior-generation Sale is an
  entry of the current generation that keeps the commercial reference -
  never a `sale_return`, never altering that Sale's pending.
- The two return doors have independent quotas and never share them.
  `record_sale_return` consumes only `pending = -SUM(delta)` over the
  Sale's lifecycle kinds in the current generation. The linked entry
  (`register_entry(origin="sale_return")`) consumes only
  `prior_quota = prior_deduction - reentered` - lifecycle kinds in closed
  generations minus the `receipt` rows already linked to the Sale - capped
  by `outstanding = pending + prior_quota`, i.e.
  `max(0, min(prior_quota, outstanding))`. A Sale with no net prior
  deduction is refused with `EntryCurrentGenerationSaleError` (its units
  belong to the return door), while an exhausted prior quota keeps
  `EntryExceedsReentryQuotaError`. Entry-then-return, return-then-entry
  and interleaved sequences must all be able to consume the Sale's total
  without duplicating a unit.
- A modification's positive stock delta is bounded by the Sale's current
  pending for that Product: `max(0, min(R, P))`, computed under the locked
  `StockLevel`. It therefore never restocks units the Sale never deducted
  in the current generation and never drives the pending negative. Negative
  deltas (increases and additions) are not bounded by `P`; they remain
  subject to the physical availability check. Historical positive
  `sale_modification` rows created before this rule may leave `P < 0`; they
  are ledger history and are never rewritten.
- Cancelling a Sale restitutes, in the same transaction as the status
  change, exactly the units that Sale still has deducted in the current
  control generation (`max(0, pending)`), as one positive
  `sale_cancellation` movement per Product. It never restitutes
  closed-generation deductions: those units keep their prior-generation
  entry door, and the generation is never rewritten. A Product whose
  control is inactive at cancellation receives no movement and no deferred
  debt. The restitution happens once per Sale and Product and is backed by
  a partial unique constraint; the cancellation is terminal, atomic and
  idempotent. The current-generation explicit return is structurally closed
  when the pending reaches zero; the closed-generation linked entry stays
  available. Manual inventory writes require the `inventory.*` catalog
  permissions (Administrator-only); sale-derived movements ride on the
  existing sale permissions, and Vendor-facing availability is
  informational - the server re-validates at confirmation.
- A Product without active control is `uncontrolled`, not out of stock: its
  balance is unknown, never rendered as `0`, never counted as agotado, and never
  alerts. One `stock_state(quantity, min_level, *, is_control_active)` predicate
  (explicit control flag, never inferred from `quantity == 0`) and one
  `with_stock_state(queryset)` SQL annotation classify every surface with a
  parity test; templates never compute a state or compare against the minimum.
- The per-product minimum is configuration, not balance: `set_minimum_level`
  requires active control (never creates a `StockLevel` just to store a
  minimum), is preserved by deactivation and kept by reactivation, `0` never
  produces `low`, and a real change emits `STOCK_MINIMUM_LEVEL_CHANGED` in the
  same transaction (no row on a no-op). Commercially inactive Products keep
  their state and history but are excluded from counters, the sidebar badge and
  Vendor availability.

Domain exceptions should be specific and map to something a view can
present as a form/flash error, e.g. `UnresolvablePriceError`,
`SaleNotOwnedByVendorError`, `InactiveClientError`,
`CannotDeactivateDefaultPriceListError`, `PriceListAssignedToClientsError`,
`PriceListMaxActiveError`, `NonIntegerPriceError`.

---

## 8. Persistence Guidelines

- **PostgreSQL is required in every environment, including local
  development and the test suite - SQLite is not an acceptable substitute**
  (`docs/spec-mvp.md`, Testing Decisions). `SELECT ... FOR UPDATE` locking
  for `ReceiptSequence` and UUID7 primary keys are not reliably supported
  the same way on SQLite; a "SQLite for quick local dev" shortcut would
  silently invalidate the concurrency guarantee from ADR 0003.
- PostgreSQL via Django ORM (`psycopg`). No raw SQL unless a specific
  aggregation or database constraint genuinely cannot be expressed
  reasonably in the ORM - and if so, isolate it in the repository-like query
  method or the owning migration, never inline in a view.
- Migrations are reviewed like code: one logical schema change per
  migration where practical; never edit an already-applied migration.
- `ReceiptSequence` numbering uses `SELECT ... FOR UPDATE` inside the same
  transaction that creates the `Sale` and `Receipt` (ADR 0003) - the
  original explicit row-locking seam. ADR 0017 adds the
  `SaleConfirmationAttempt` row lock and the existing Sale row lock used by
  modifications/cancellations; keep their order as documented below.
- A confirmation carrying a `SaleConfirmationAttempt` follows the lock
  order `SaleConfirmationAttempt -> Client -> Sale -> StockLevel (ascending
  product id) -> ReceiptSequence` (ADR 0017). Recovery and failure
  transitions lock only the attempt. A route that does not use an attempt
  starts at `Client` and never acquires an attempt after it.
- Use database constraints (not just service-level checks) for invariants
  that must hold regardless of code path: non-nullable `Client.price_list`,
  unique `(price_list, product)` on `PriceListItem`, unique `event year`
  on `ReceiptSequence`. A partial unique index on `PriceList.is_default`
  (where true) guarantees at most one default; a `CheckConstraint`
  (`price >= MIN_PRICE`, 50 COP) backs BR-012. `SaleConfirmationAttempt`
  carries one `CheckConstraint` for `status`/`sale` with OR alternatives
  (`pending` and `failed` without Sale, `confirmed` with Sale), one for
  `status`/`resolved_at`, and the timestamp order `created_at <= claimed_at <
  lease_expires_at`, `resolved_at >= created_at`. There is deliberately no
  presentation or acknowledgment state (ADR 0018 / UIX-070): a confirmed
  attempt is final. Its `sale` is
  one-to-one, its idempotency key is globally unique, and a composite FK
  `(sale_id, actor_id, idempotency_key)` to
  `Sale(id, vendor_id, idempotency_key)` enforces the actor/key
  association, backed by a unique constraint on
  `Sale(id, vendor_id, idempotency_key)`. Django 6.1 has no
  `CompositeForeignKey`; that one FK is declared with SQL in the migration
  as a deliberate integrity exception.
- The 5-active `PriceList` quota **cannot be a SQL constraint** (PostgreSQL
  cannot count rows inside a check) - it is enforced in the service under a
  transaction-scoped `pg_advisory_xact_lock` that serializes create and
  reactivate, so the ceiling holds even concurrently (BR-015). This is the
  single allowed raw-SQL advisory-lock call alongside the `ReceiptSequence`
  row lock.
- **Company logo persistence (ADR 0019).** `CompanyLogo` is a fixed-UUID
  singleton (`00000000-0000-0000-0000-000000000001`) with a
  `CheckConstraint` that permits no other id, created by a data migration
  (`company.0002`; ticket 02, 2026-11-16).
  `CompanyLogoVersion` stores `version`, a unique storage `token`, the real
  `master_name`/`display_name`/`small_name` returned by `storage.save()`, and
  `created_at`; it is retention metadata, not a UI history. The service
  processes images in memory, locks the singleton, writes the three variants
  under a unique token directory, captures the real names, then creates the
  version row, updates the singleton and audits in one transaction. The
  PostgreSQL transaction is not atomic with the storage: on a write failure
  the saved real names are deleted and the singleton stays untouched; on a
  database failure after files are written, the files are unreferenced
  orphans and the singleton stays untouched. Never assume a requested storage
  name is preserved; the public view resolves the real name from the version
  row. Retention is 395 days from `created_at`; `apps/company/pruning.py` owns
  the maintenance doors. `prune_company_logo_versions` is scheduled with
  `transaction.on_commit` after every successful save and every successful
  removal (never after a no-op), deletes only versions with `created_at`
  strictly older than `now - 395 days`, always excludes the singleton's current
  version, treats a missing file as deleted, and keeps a version's row and
  names when any other file deletion fails, so a later save retries; a prune
  failure never turns a committed save into an error. It leaves the now-empty
  token directory behind for the cleanup command. `AuditLog` is never
  touched. `cleanup_company_logo_orphans` is a manual, dry-run capable recovery
  command that holds the singleton lock, verifies that every stored version and
  the current identity point inside their own token directory, requires a
  working storage `listdir`, and only then deletes unreferenced UUID token
  directories, keeping a token that contains nested entries; a missing
  singleton or current version row, an unverifiable reference or an
  unsupported/failing listing backend aborts with nothing deleted.
  Removing the logo clears the current fields, increments the version and
  resets the shape, but does not delete prior versions or their metadata
  before retention. The public logo cache `max-age` is computed from
  `created_at` and the retention; it never exceeds the remaining retention.
  `CompanyLogo` and `CompanyLogoVersion` are not registered in Admin.
- Index fields used in the Administrator's `sales` filter views
  (`Sale.created_at`, `Sale.client`, `Sale.vendor`) since Section 16 of
  `docs/PRD.md` requires filtering by all three.
- `AuditLog` rows are write-once from the application layer: no update/delete
  code path may ever target this model (ADR 0002).

---

## 9. API Guidelines

There is **no public JSON API in the MVP** (ADR 0004). "Endpoints" in this
project are either **Django Admin** (the technical-superuser-only console,
including the read-only `AuditLogAdmin`) or **custom Django
views** returning full-page HTML or HTMX fragments (the `sales` flow,
including its Administrator list/filter/detail/receipt views and its
`sales:admin_modify | admin_cancel` write screens, the Vendor's
`sales:my_sales | detail | receipt | modify | cancel` management screens,
plus the
`sales:restore_cart`, `sales:discard_cart` and `sales:resolve_confirmation`
recovery endpoints,
the client
management screens `customers:admin_list | detail | create | update` plus
the `customers:toggle_status` endpoint, the product management screens
`products:admin_list | detail | create | update` plus the
`products:toggle_status` endpoint, the price list management screens
`pricing:admin_list | detail | create | update | manage_items` plus the
`pricing:toggle_status` and `pricing:set_default` endpoints, the user
  management screens `accounts:users_list | users_detail | users_create |
  users_update | users_activation | user_permissions` plus the
  `accounts:users_toggle_status` endpoint, the self-service profile screen
  `accounts:my_profile`, the read-only audit query
  `audit:list`, the Administrator inventory screens
  `inventory:stocks | movements | count | batch_count | activate | history`
  plus the row-expansion fragment endpoints (entry, loss,
  configure, deactivate control, integrity verdict), the company identity page
  `company:identity` (tickets 03-04) plus the public `company:logo`, protected
  `company:logo_master` and the POST `company:remove_logo` endpoint, the
  Administrator-only `accounts:dashboard_periods` period fragment (OOB
  summary/rankings/trend data; GET-only), and the
  `reports` dashboard). The business roles never reach Django Admin (ADR
0014): the custom screens are their only CRUD surface, and the Admin
registrations are retained solely as the technical-superuser console - do not
add a *new* parallel CRUD UI beyond the custom screens already decided.
Client management was the first domain whose CRUD moved out of Admin into
custom templates (ADR 0007); Product management is the second (ADR 0008);
price list management is the third (ADR 0009); User management is the fourth;
the read-only audit query is the fifth and last (ADR 0012).

ADR 0022 adds `root` (`/`), the public site-icon routes
(`company:site_icon`, `company:site_icon_current`, `company:favicon_ico`) and
the 400/403/404/500 handlers plus the CSRF failure view. The error surfaces are
not custom page views and do not extend the shell; the public icon routes are
assets, not business screens.

Production deployment adds two infrastructure surfaces that are not business
screens: `health` (`/health/`, process liveness, never touches the database)
and `health_db` (`/health/db/`, one `SELECT 1`, `503` when PostgreSQL is
unreachable). Both answer `no-store`, expose only a status word, are
CSRF-exempt so a non-GET probe reaches their explicit `405`, and are exempt
from the superuser and HTMX-login boundaries. `/media/` is otherwise not
served in production and no generic media route is authorized: the
authenticated `product_photo` route (`/media/products/<path>`) serves only
files owned by a `Product.photo` row to a principal holding
`products.view`/`products.update`/`sales.create`/`sales.update_own`/
`sales.update_all`, answers `404` to everyone else (including anonymous
`<img>` requests), and never reaches the private company logo or another
model's files.

For the custom (non-Admin) views, keep them disciplined:

- URL names are resource-oriented and namespaced per app:
  `sales:create`, `sales:detail`, `customers:list`, `customers:admin_list`, etc.
- All custom views extend `templates/base.html` (the Application Shell, ADR
  0006). Every view returns a full page; HTMX navigates within the shell by
  extracting `#main-content` via `hx-select`. Do not return bare HTMX
  fragments for page-level navigation - only intra-page interactions (add
  to cart, search, etc.) use fragment responses. Views declare `active_nav`
  in context and set `data-page-title` on their `<main>` element.
- Form validation errors re-render the same page with errors
  attached to the form, never a bare error string.
- **HTMX form-error contract (company identity and the same pattern already
  used by the audit filter).** Validation and domain errors that must render
  a feedback fragment answer `200` with the fragment, so htmx swaps it without
  a custom `responseHandling` override. Authorization stays `403`, missing
  resources `404`, malformed/CSRF requests `400`/`403`; they are never turned
  into a success to force a swap. A successful save answers `200` with
  `HX-Redirect` so the shell and sidebar rebuild. Without JavaScript the same
  form falls back to a native POST, `400` with the full page on validation and
  `302` on success. See `docs/ui-specs/company-identity.md`.
- HTTP status codes still matter even without a JSON API: `404` for missing
  resources, `403` for permission failures, `400` for invalid full-page form
  submissions. Do not silently swallow a failure into a `200` with an error
  message. The documented exception for error feedback is the HTMX feedback
  fragment for company identity: validation/domain errors answer `200` so htmx
  swaps the fragment without a custom `responseHandling` override;
  authorization still answers `403` and never becomes a success. The native
  no-JavaScript form keeps `400` on validation. The HTMX session redirect is a
  separate transport adaptation, not error feedback: it answers `200` with
  `HX-Redirect` and no body (ADR 0022).
- If DRF is introduced later, it must call the existing `services.py`
  functions - it must not reimplement business rules in serializers.

---

## 10. Authentication & Authorization

- **Custom `User` model from day one** (ADR 0001): extends `AbstractUser`,
  `email` is `USERNAME_FIELD`. Never introduce a second "profile" table for
  core identity fields.
- Session-based authentication (Django's default), not JWT - there is no
  API to authenticate against in the MVP.
- **Password policy (BUG-114 / SEC-001, 2026-11-21).** The effective
  `AUTH_PASSWORD_VALIDATORS` follows NIST SP 800-63B-4 / OWASP for a
  deployment without mandatory MFA: a 15-character minimum, Django's
  common-password blocklist, an email/first-name/last-name similarity check,
  and a lightweight repetition/sequence check (including reversed keyboard
  rows and runs of four or more equal characters). There is deliberately no
  `NumericPasswordValidator` (a long, unpredictable numeric password is
  valid), no composition rule, no periodic expiration, no maximum length, no
  stripping, no lowercasing and no paste block. The constants and validator
  paths live in `apps/accounts/password_policy.py`; the classes live in
  `apps/accounts/password_validation.py`; `config/settings/base.py` is their
  only wiring point, and `dev`/`test` no longer disable the policy. The reset
  and activation set-password screen uses `AccountSetPasswordForm`, which
  attaches policy errors to the new-password field while the mismatch stays
  on the confirmation field. The server validates the new password before
  the confirmation: while it is empty or fails policy, Confirmar does not
  report its own required or mismatch error. The client checks empty and
  length first and blocks a server-rendered New policy error; the server
  owns the blocklist, similarity and repetition rules.
  Its help line is the runtime constant, hidden while the new password has
  any own error (required, length, common, similarity or repetition) and
  restored on the first edit; a pure mismatch leaves it visible because the
  new password itself is valid. The consolidated screen contract, message
  table and acceptance evidence live in `docs/ui-specs/password-reset.md`.
- **Roles map to Django's built-in `Group` model** (`CONTEXT.md`: "Group" -
  avoid inventing a custom `Role` model; Django's `Group` + `Permission`
  system already provides exactly the base-permissions-plus-individual-
  overrides behavior the PRD requires (FR-005, FR-006, BR-010): a
  `User`'s effective permissions are the union of their `Group`s'
  permissions and their direct `user_permissions`. **Two seed Groups exist
  from migration time**: `Administrador` (every catalog permission) and
  `Usuario general` (the base vendor set).
- The **permission catalog is defined in code** (`accounts` app), as Django
  `Permission` entries with explicit codenames, per `docs/spec-mvp.md`:

  ```
  sales.create, sales.view_own, sales.update_own, sales.cancel_own
  sales.view_all, sales.update_all, sales.cancel_all, sales.export
  customers.view, customers.create, customers.update, customers.deactivate
  products.view, products.create, products.update, products.deactivate
  price_lists.view, price_lists.create, price_lists.update,
  price_lists.manage_items, price_lists.deactivate, price_lists.set_default
  users.view, users.create, users.update, users.deactivate, users.permissions
  audit.view
  inventory.view, inventory.adjust, inventory.configure
  company.manage_logo
  ```

  The sale permissions are split by scope: the `*_own` codenames cover a
  Vendor's own Sales (BR-007), the `*_all` codenames cover every Sale, and
  `sales.create` is Vendor-only - the Vendor registers Sales, the
  Administrator reviews them. `Administrador` group: every catalog codename
  **except** `sales.create` and the three `sales.*_own` (28 permissions; the
  24 pre-inventory codenames plus the three `inventory.*` and
  `company.manage_logo`). `Usuario general`
  group: `sales.create`, `sales.view_own`,
  `sales.update_own`, `sales.cancel_own`, `customers.view`, `products.view`
  (6 permissions). This keeps the catalog extensible (NFR-005) without a
  bespoke permissions model - adding a permission means adding a codename in
  `apps/accounts/permission_catalog.py` (the single source of truth shared
  by the runtime module and the data migrations), not migrating a custom
  schema. **`inventory.view`, `inventory.adjust` and `inventory.configure`
  (ADR 0016, approved 2026-10) are the catalog's stock-control extension -
  there is deliberately no second permission system.** They are
  seeded bidirectionally by the `accounts.0007` data migration through the
  same `sync_permission_catalog()` mechanism (taking the catalog 28 -> 31
  and `Administrador` 24 -> 27). **`company.manage_logo` (ADR 0019, approved
  2026-11-15) is seeded by `accounts.0008`** through the same mechanism
  (taking the catalog 31 -> 32 and `Administrador` 27 -> 28); it is the only
  permission for the company identity and is Administrator-only. The catalog
  target is those 32 codenames; `accounts.0008` landed the 32nd (ticket 02,
  2026-11-16) and the permission gates the shipped logo services, the
  protected master view, the Empresa page (ticket 03, 2026-11-16) and the
  shape-only and removal paths (ticket 04, 2026-11-16).
  Manual inventory writes require
  them (Administrator-only); sale-derived stock movements require no
  inventory permission - they ride on the sale permissions - and
  Vendor-facing availability is visible without any new codename.
  Within the manual writes, entry/loss/count/repair require
  `inventory.adjust`; configuring the minimum and activating/deactivating the
  control require `inventory.configure`; the integrity check requires
  `inventory.view` (it writes only its verdict audit row and changes no balance).
  The inventory UI specification (`docs/ui-specs/inventory-admin.md`, approved
  2026-11) adds no codename; its screens shipped through ticket 11, including
  the dashboard Existencias section and the informational Vendor availability
  in the sale flow.
  `company.manage_logo` is the company identity's only codename: it gates the
  `company:identity` page (image, shape-only save and removal), the protected
  master logo view and the removal endpoint, and the company services also
  check it. The Vendor sees the
  identity but never the administration entry or endpoints. The
  `accounts:user_permissions` screen remains scoped to the six `Usuario
  general` baseline permissions and does not expose this codename.
  `sales.export` (ADR 0011) is Administrator-only: extracting the
  sales dataset out of the system is a distinct capability from reading a
  Sale on screen, so a Vendor holding `sales.view_own` is still denied the
  `sales:export` endpoint (403).
- **Ownership and runtime resolution live in `apps/accounts/permissions.py`,**
  not in `services.py` or scattered views. The catalog data itself lives in
  `apps/accounts/permission_catalog.py` (pure constants, no ORM imports), so
  the runtime module and the `accounts.0003`, `accounts.0006`,
  `accounts.0007` and `accounts.0008` data migrations
  share one source of truth. `permissions.py` re-exports those constants and
  holds `sync_permission_catalog()` (idempotent, **bidirectional** seed
  called by data migrations `accounts.0003`, `accounts.0006`,
  `accounts.0007` and `accounts.0008`; it creates
  missing Permissions, ensures both role Groups exist, reconciles each
  declared Group's permissions to exactly its `GROUP_PERMISSIONS`
  composition - never touching direct grants or overrides), the state
  model, and the services: `has_permission(user, codename)`,
  `get_effective_permissions(user)`, `permission_states(user)`,
  `set_user_permission`, `clear_user_permission`, `restore_user_permission`.
  Effective permissions are `(Group union direct grants) minus explicit
  revokes` - a revoke always wins, even over a direct grant (BR-010); a
  superuser bypasses to the full catalog. Explicit revokes are stored as
  `UserPermissionOverride` rows (`accounts` model, unique per
  `(user, permission)`); an explicit grant clears the standing override,
  and `restore` removes both the direct grant and the override.
  `has_permission` returns `False` for any codename outside the catalog and
  for inactive Users; enforce with it (not Django's auto-perms, which carry
  `codename`s like `sales.view_sale`) in Admin/`ModelAdmin` hooks and custom
  views that gate catalog permissions. Custom (non-Admin) views use the
  shared `require_catalog_permission(codename)` /
  `require_any_catalog_permission(*codenames)` decorators
  (`accounts/permissions.py`) after `login_required` - they raise `403`
  unless the catalog codename is effectively held, and they are the only
  permission decorators used by the custom sales/customers/products/users
  views;
  never substitute `permission_required`/`add_`/`view_` codenames.
  Ownership decisions for shared routes (an `*_own` Vendor vs. an
  `*_all` Administrator on the same URL) are resolved in the view via
  `_load_sale_for_actor`, never by the URL naming a role; the predicate
  behind it is `apps/sales/access.py` (`can_view_sale`), which the inventory
  ledger also consults before rendering a Sale link, so a link never lands
  on a route that would answer 404.
- **Sale write actions share one decision between visibility and
  authorization.** `apps/sales/access.py` holds
  `sale_action_decision(user, sale, action, *, effective=None)`, which
  returns the effective scope (`*_all`, own `*_own`, missing permission or
  not-owner). `_require_sale_authorization` maps that decision to the
  existing `SaleOperationNotPermittedError` / `SaleNotOwnedByVendorError`,
  and the detail views map the same result to `can_update` / `can_cancel`.
  `can_view_sale` remains the separate read-scope predicate used by
  `_load_sale_for_actor`. Do not duplicate the write rule in a template or
  a second helper. `register_sale` also checks `sales.create` inside the
  service; the confirmation view translates that denial to `403`. No
  catalog codename, Group or migration changes for this.
- **Django Admin is superuser-only (ADR 0014).** Access requires
  `is_active=True` **and** `is_superuser=True` - `is_staff` alone is not
  sufficient. The mechanism is `SnackSalesAdminSite(AdminSite)`, registered
  through `AdminConfig.default_site`, keeping the site name and the `admin`
  namespace unchanged so existing URLs and registrations are untouched. It
  overrides `has_permission` (covering direct access to every internal Admin
  page) and `login_form` (so the Admin login rejects a non-superuser
  explicitly - the stock `AdminAuthenticationForm` checks only `is_staff`).
  `UserAdmin`, `ClientAdmin`, `ProductAdmin`, `PriceListAdmin` (with its
  `PriceListItem` inline) and the read-only `AuditLogAdmin` stay registered
  unchanged; no `Sale`/`SaleItem`/`Receipt` admin is added. `CompanyLogo` and
  `CompanyLogoVersion` are deliberately not registered: the company service is
  their only write path, so Admin cannot bypass its validation or audit. The
  `CatalogPermissionAdminMixin` that once re-rooted Admin's permission hooks
  onto the catalog codenames has been **removed** (ADR 0014): a superuser
  bypasses the catalog, so in a superuser-only Admin it was inert. Its removal is
  dead-code elimination, **not** a security guarantee - Django's default model
  permissions depend on the acting user's *effective* permissions, and the real
  denial guarantee is the site-level `has_permission` boundary.
- **Business-route boundary, centralized and fail-closed (ADR 0014).** A
  middleware implementing `process_view()` (registered after
  `AuthenticationMiddleware`) denies the technical superuser every non-exempt,
  non-Admin route by method: `GET`/`HEAD` redirect to `/admin/` (`302`);
  `POST`/`PUT`/`PATCH`/`DELETE` return `403`; `OPTIONS` returns `403` and is
  never redirected. The view is never executed and no side effect occurs.
  Denial is the default, so a route added later is denied to the superuser
  until deliberately exempted. The only exemptions are the `admin` namespace,
  the six authentication endpoints (`accounts:login`, `accounts:logout`,
  `accounts:password_reset`, `accounts:password_reset_done`,
  `accounts:password_reset_confirm`, `accounts:password_reset_complete`) and
  static assets (`WhiteNoiseMiddleware` serves them before URL resolution, so
  the hook never sees them). The `MEDIA_URL` prefix is exempt in `DEBUG`
  because Django Admin loads uploaded product photos (`ProductAdmin.photo`
  renders `photo.url`); the exemption is strictly the media prefix and never
  grants access to a business view. In production the authenticated
  `product_photo` view replaces that prefix, is gated by the product/sale
  catalog permissions and is exempt for the technical superuser so the Admin
  thumbnail keeps loading. The public company logo route
  `company:logo` is also exempt: it is a brand asset needed by the anonymous
  login page and exposes no business data. ADR 0022 adds the public
  `company:site_icon`, `company:site_icon_current` and `company:favicon_ico`
  routes to the same asset exemption. The protected `company:logo_master`
  route is **not** exempt. The infrastructure endpoints `health` and
  `health_db` are exempt from both this boundary and the HTMX login redirect;
  they carry no business data and expose only a status word. The general
  permission-catalog bypass in
  `has_permission`/`get_effective_permissions` is **not** touched.
- **Login dispatch by account state (ADR 0014).** After authentication the
  destination is: superuser → `/admin/`; member of `Administrador` → `/panel/`
  (administrative dashboard); member of `Usuario general` → `/panel/` (vendor
  workspace); no business Group → `/panel/` with no effective business
  privileges; member of both Groups → `Administrador` wins. Opening `/panel/`
  is not the same as being authorized to perform business operations: a
  no-role account may see the empty workspace but holds no effective permission
  and cannot execute an operation through a direct business URL. No "no access"
  screen is introduced. The target `is_staff` state matches the boundary:
  technical superuser `True`; `Administrador`, `Usuario general` and no-role
  `False`.
- **`LOGIN_URL` is `accounts:login`.** The setting is the single correction
  for the protected views that used Django's default `/accounts/login/` path;
  the existing native `login_required` redirects remain native. The `/` root
  route is a non-permanent redirect to `accounts:dashboard`, so the superuser
  boundary sees a resolved route and sends the technical superuser to
  `/admin/`, the anonymous user to the login, and every business principal to
  the role-aware hub. `HtmxLoginRedirectMiddleware` is the transport adaptation
  for an unauthenticated HTMX request: it returns `200 + HX-Redirect` to
  `reverse("accounts:login")`, avoiding both the empty `#main-content` swap and
  the login page inserted into a fragment. Its exemptions are the six
  authentication routes, the public identity/site-icon routes, the `admin`
  namespace, static assets and the media prefix in `DEBUG`; it never replaces
  `login_required` for native requests. Ticket 09 (2026-11-25) shipped it: the
  response is `200`, `HX-Redirect` to the login and `Cache-Control: no-store`,
  the protected view never runs (an expired-session POST leaves no side
  effect), and a session still carrying `_auth_user_id` queues "Tu sesión
  expiró. Inicia sesión de nuevo." for the login page (warnings render amber
  and wait for the user); a first anonymous request does not invent it. See
  ADR 0022 and `docs/ui-specs/error-pages.md`.
- **Permission management is a custom screen, not a Django Admin form:**
  `accounts:user_permissions` (`usuarios/<uuid:pk>/permisos/`) renders exactly
  the six `Usuario general` baseline permissions
  (`GENERAL_USER_ELIGIBLE_PERMISSIONS`) as revoke/restore toggles - never
  `*_all`, `sales.export`, admin codenames, nor the rest of the catalog. There
  is no `grant` action and no global Save: restoring is the exact inverse of
  revoking, so the effective rule (`(Group ∪ direct grants) − revokes`) is
  preserved by construction. It is entered from the custom user detail and
  gated at the view by `users.permissions` (a `require_catalog_permission`
  decorator -> `403`), mirroring the service-layer guard - an actor who does
  not effectively hold `users.permissions` (or is `None`) raises
  `PermissionManagementNotAllowedError`, and a non-superuser
  Administrator cannot revoke their own `users.permissions` (raises
  `CannotRevokeOwnAdminPermissionError`). Each real revoke/restore is
  audited atomically as one `PERMISSION_CHANGED` row with the before/after
  state in `AuditLog` (`entity_type="accounts.user"`,
  `field="permission.<codename>"`); the screen shows "Revocado el [fecha] por
  [autor]" when an audit author exists. The POST answers the affected row
  fragment when the request carries the HTMX header (`hx-swap="outerHTML"`),
  and falls back to a PRG redirect otherwise.
- Password recovery uses Django's built-in token-based reset flow over
  email (`EMAIL_BACKEND` is pending a provider decision - see Section 21).
- **Self-service profile ("Mi perfil", ADR 0013).** `accounts:my_profile`
  (`/mi-perfil/`) lets any authenticated User edit their own first name and
  last name and rotate their own password in session. It is a capability of
  every active account, not a catalogued permission: it adds no codename, no
  role gate and no `sidebar_groups_for` entry, and the backend requires only
  authentication. The identity write goes through `update_own_profile`, which
  delegates to `update_user` with the User's own current email and
  `is_staff`/`is_superuser`, so a privileged account can never be demoted and
  the target is always the User in session - never a value from the request;
  the service ignores email, `is_active`, `is_staff`, `is_superuser`, groups
  and permissions. The password card posts the same URL with a hidden `form`
  discriminator (`identity` | `password`); a missing or unknown value is
  `400`. A password change conserves the current session and invalidates the
  account's other sessions through Django's native mechanism
  (`PasswordChangeForm.save()` plus `update_session_auth_hash`), the same
  native pattern as the reset flow, with no bespoke session system. Each real
  change is audited once as `USER_UPDATED` (one row per changed identity
  field, `field="password"` with null values for the password) inside one
  `transaction.atomic()`; the server never stores, echoes or audits a
  password, hash or token. The profile's browser-memory draft is covered by
  UIX-126 below. **UIX-124 (2026-11-21):** the password card marks all three
  fields as required, renders the environment's validator help texts as a
  bullet list, validates Nueva contraseña (required and policy) before
  Confirmar nueva contraseña (required and equal), and paints both new fields
  red for a mismatch while showing one sentence under Confirmar. The shared
  `templates/components/password_inline_validation.html` mirrors only empty,
  length and mismatch; the blocklist, similarity and repetition rules remain
  server-owned in `ProfilePasswordChangeForm`. The screen uses the transient
  message banner (`messages_auto_dismiss_ms=4000`, close control
  "Cerrar aviso"), and a no-op identity submission reports
  `messages.info("No hubo cambios en tus datos personales.")` instead of
  claiming an update. Full screen reference: `docs/ui-specs/my-profile.md`.
  **UIX-125 (2026-11-21):** both profile forms declare
  `hx-swap="outerHTML show:none"` to suppress htmx's boosted top scroll, and
  `templates/components/profile_scroll.html` saves `window.scrollY` as
  `profile_scroll_y` only when a profile request is really sent, restores it
  instantly on `DOMContentLoaded`/`htmx:afterSwap`, and clears the key in the
  same act. Response/transport errors clear it, as does a later page without
  the `data-profile-page` marker. The standard `current-password` /
  `new-password` autocomplete attributes are unchanged; the browser's native
  password-manager dialog is outside web control.
  **UIX-126 (2026-11-21):** the policy lives in an independent, always-visible
  "Reglas a considerar" block (`password-rules`) separate from the field's
  error slot; `PASSWORD_VALIDATORS` orders length first and the component
  renders only `errors.0`, so a field never concatenates validator messages.
  `templates/components/profile_password_draft.html` keeps the typed draft in
  browser memory only and restores New/Confirm after a validation swap
  (Contraseña actual always stays empty); success and request errors
  discard it. The server still never echoes or stores a password.
  **UIX-127 (2026-11-22):** the profile's scroll outcome is conditional: a
  validation error restores the stored position, while a successful result
  with a `[data-messages]` banner scrolls to the top so the confirmation is
  visible. The shared transient banner now auto-hides `success` **and** `info`
  after its delay, always keeping the manual "Cerrar aviso" control; `error`
  and `warning` still wait for the user.
  **UIX-128 (2026-11-23):** the profile client defers Confirmar's
  required/mismatch check to the server so New's policy error always appears
  first; New/Confirm remain in the browser draft, Contraseña actual is always
  empty after a failed send, and the New/Confirm eye state is stored as
  booleans in `sessionStorage` (`profile_password_visible`) only for the error
  render, applied through Alpine and consumed immediately. A reload, success
  or clean visit leaves the inputs hidden. No confirmation modal is added.
  **UIX-130 (2026-11-23):** the profile no longer blocks an empty/short New
  either: the client submits once and the server returns Contraseña actual,
  New and Confirmar errors together, clearing Contraseña actual hidden in the
  same render. Only New/Confirm keep values and eye state; the reset flow
  keeps its local checks.
- **Deactivating a `User` does not invalidate the already-issued session row.**
  This is a confirmed, deliberate scope decision (`docs/spec-mvp.md`, Out
  of Scope: "Session invalidation on user deactivation"), not an oversight
  to fix silently. Django's `ModelBackend` stops authenticating an inactive
  account on the next request (`get_user` rejects it), so `LoginRequiredMixin`
  redirects to the login page before any view runs: the session row and its
  data survive, but the principal is no longer authenticated. `has_permission`
  also returns `False`, so catalog-gated views and services deny the account,
  and it cannot authenticate again. In the current implementation a deactivated
  Vendor cannot start or finish a Sale. The Vendor Home keeps its "Tu cuenta
  está inactiva..." presentation guard for a view invoked directly, but the
  real HTTP path is the login redirect. Do not add session-invalidation
  middleware without first confirming the scope has changed.

---

## 11. Testing

| Level | Scope | Database | Location |
|---|---|---|---|
| Unit | Services, forms, price resolution, permission checks | Factories, no real DB where avoidable | `apps/<app>/tests/` |
| Integration | ORM queries, transactions, `ReceiptSequence` locking, full view flows | Real PostgreSQL (Docker) | `apps/<app>/tests/`, `tests/` |
| E2E | Full user flows through views/HTMX (e.g. register a sale end to end) | Real PostgreSQL (Docker) | `tests/` |

- Use `pytest` + `pytest-django`, markers as declared in `pyproject.toml`
  (`unit`, `integration`, `e2e`).
- Use `factory-boy` factories for domain objects (`ClientFactory`,
  `ProductFactory`, `PriceListFactory`, `SaleFactory`) - never hand-built
  dicts duplicated across test files.

**Factory conventions (mandatory, not aspirational):**

- One `factories.py` per app, at `apps/<app>/tests/factories.py`, owning
  the factories for **that app's own models only** - `ClientFactory` lives
  in `apps/customers/tests/factories.py`, not in a shared root-level
  `tests/factories.py`. A shared factories module becomes the same kind of
  merge-conflict magnet and cross-app coupling we already reject for
  `core/exceptions.py` (Section 7) - do not reintroduce it here.
- A factory for a model with required relations uses `factory.SubFactory`
  to build them, following the same cross-app dependency direction the
  services already have (e.g. `apps/sales/tests/factories.py` imports
  `ClientFactory` from `customers` and `ProductFactory` from `products`,
  the same way `sales/services.py` depends on those apps). Do not create
  unrelated dependent objects automatically merely because a relationship
  exists - `SubFactory` should provide the required relationship while
  keeping factory defaults predictable and composable.
- **Name collision to actively avoid:** `pytest-django` ships a built-in
  `client` fixture (the HTTP test client). Because our ubiquitous language
  also uses `Client` for the store entity, never define a pytest fixture
  named `client` for `ClientFactory` output - it will silently shadow
  Django's test client and produce confusing failures in any test that
  also makes HTTP requests. Prefer instantiating factories directly in the
  test body (`ClientFactory()`) over wrapping every factory in a fixture;
  reserve `conftest.py` fixtures for a genuinely shared, unmodified object
  reused verbatim across many tests in the same file (e.g. one
  `active_price_list` fixture used read-only by ten `pricing` tests) -
  not as a default wrapper for every factory.
- **Known anti-pattern to never reintroduce:** duplicated hand-rolled
  helpers like `_make_client()`, `_make_product()`, `_make_sale()` copied
  across test classes. This was found and remediated in this codebase once
  already (~15 duplicated 4-line setup helpers in `sales/tests/test_views.py`
  and elsewhere) - if you encounter this pattern again (in new code or
  code you're touching), replace it with the matching app's factory in the
  same commit that touches that test file, do not leave the old helper
  "just in case."
- **Factory scope and defaults:** factories provide valid, predictable
  domain-object defaults and should not encode test-specific scenarios or
  business workflows. Use `factory.Sequence` for fields requiring
  uniqueness and `factory.Faker` only where realistic generated values
  improve test readability. Test-specific state should remain explicit at
  the call site (for example, create an active object by default and explicitly
  override `is_active=False` in a test that needs an inactive object).
- **Factory coverage:** create factories for domain models that are
  actually exercised by tests and benefit from reusable setup. Do not create
  factories mechanically for every model merely because a model exists.
  Each factory must live in the `factories.py` of the app that owns its
  model. If a model is intentionally left without a factory, document the
  reason rather than introducing an unnecessary abstraction.
- **Factory migration rule:** when replacing existing hand-rolled
  setup, preserve the test's existing semantic state and assertions. Do not
  change production code, business logic, or the behavior being tested merely
  to make a factory easier to use. If a test-specific setup cannot be
  represented cleanly by the factory defaults, keep that state explicit in
  the test rather than distorting the factory's normal defaults.
- Naming convention: `test_<behavior>_when_<condition>_should_<outcome>`,
  e.g. `test_resolve_price_when_missing_in_client_list_should_use_default`.
- Price resolution (`pricing`) and the sale lifecycle (`sales`) are the
  highest-risk areas per `docs/PRD.md` Section 17 - they require the most
  thorough test coverage, including edge cases explicitly listed in
  `docs/PRD.md` Section 20 (Given/When/Then acceptance criteria) - treat those
  as a starting checklist of required test cases, not just documentation.
- Mock external boundaries (email sending) in unit tests; use the real
  console/test email backend in integration tests where feasible.

**Minimum required test seams** (`docs/spec-mvp.md`, Testing Decisions) -
treat these as non-negotiable coverage, not aspirational:
1. Price resolution: `Client`'s list → default list → unavailable, for a
   given `Product`.
2. Sale creation: atomic creation of `Sale` + `SaleItem`s + `Receipt` +
   `ReceiptSequence` increment, all-or-nothing.
3. Sale modification: only active `Product`s with a current resolvable
   price are addable; inactive or unpriced `Product`s already present
   remain but can only be kept, reduced or removed, never increased or
   re-added. Corrections are always allowed; increasing an existing line or
   adding a new one requires an active `Product`, a current price and an
   active `Client`. An existing line's frozen `unit_price` applies to every
   unit, including units added by an increase; the current price is only a
   permission gate, never a reprice. A new line is priced at the current
   price and is reconfirmed if that price differs from the one shown.
   The Client is immutable; at least one line always remains; `version`
   increments only on a real change; a stale `expected_version` is
   rejected; status transitions correctly; a modification that mixes a
   correction with a unit-adding operation is rejected whole when the
   Client is inactive.
4. Permission enforcement: a `Vendor` cannot reach Administrator-only
   views/Admin pages, cannot modify another `Vendor`'s `Sale`.
5. `AuditLog` generation: correct records for each auditable operation
   listed in `docs/spec-mvp.md` user story 69.
6. Receipt number concurrency: concurrent sale creation produces unique,
   sequential numbers (this is the test that exercises the `SELECT ...
   FOR UPDATE` locking from ADR 0003 - it must run against real
   PostgreSQL, not a mock).
7. PriceList lifecycle: default untouchable, client-assigned block, idempotent
   deactivate/reactivate, and the 5-active quota on create/reactivate -
   including a real concurrent race at the quota edge that must yield exactly
   one winner (`docs/spec-mvp.md`, Testing Decisions; exercises the
   `pg_advisory_xact_lock` from BR-015).
8. Sale registration idempotency: a sequential retry returns the existing
   `Sale` and consumes no second receipt number, and a genuinely concurrent
   pair of confirmations produces exactly one `Sale` (BR-020). A confirmation
   carrying a key requires a `SaleConfirmationAttempt`; the attempt row is
   locked before `Client` and serializes the race. The replay lookup must
   stay actor-scoped: another user's key is not a way to read the `Sale`.
   The old nested savepoint is a defensive fallback, not the normal arbiter.
   Cover replay without duplicated stock, `Receipt`, `ReceiptSequence` or
   audit rows.
9. Cancellation rules (BR-023, ADR 0021): a closed-list reason is required,
   `otro` demands notes, a cancelled `Sale` is read-only everywhere, and the
   `SALE_CANCELLED` audit rows land in the same transaction as the status
   change. The cancellation restitutes the current-generation pending as one
   `sale_cancellation` per Product, fails whole on stock contention (`409`,
   retry safe, sale unchanged), is idempotent on replay, and is backed by the
   partial unique constraint on `(sale, product)`. The receipt keeps its
   number and shows the ANULADA band plus the cancellation date, actor,
   reason and note.
10. Inventory stock control (ADR 0016, approved 2026-10 - **the
    activation-cycle and manual-operation seams ship with tickets 01-02,
    and the sale-registration deduction seam with ticket 03, and the
    modification-adjustment / no-restock-on-cancellation seam with ticket
    04, and the current-generation return seam - pending cap plus
    prior-generation refusal - with ticket 05, and the prior-generation
    sale-linked entry seam - mandatory Sale reference and note, real
    historical deduction, prior-generation quota, `receipt` of the
    current generation - with ticket 06 (refined 2026-10: the quota is
    `prior_quota` bounded by `outstanding`, separate from the pending,
    with `EntryCurrentGenerationSaleError` for a Sale without net prior
    deduction), and the batch-counting seam -
    per-product transaction, four-category classification and
    replay-never-double-applies - with ticket 07, and the
    consistency/repair seam - a lock-free single-statement verdict
    audited with its triggering operation, divergence repairable only
    with a coherent chain, incidents refused with a typed error - with
    ticket 08**): the
    balance/ledger invariant (`quantity == SUM(delta)`)
    under concurrency; the control-generation bridge (no retroactive
    movements; reactivation counts from scratch); sale atomicity with stock
    (insufficient stock rejects the whole confirmation per product); the
    modification adjustment (each touched line moves by the sign of its
    physical change, untouched lines write nothing, a positive delta is
    capped by the current pending as `max(0, min(R, P))`, a shortfall
    rejects the whole edit with the Sale's previous content and version, and
    cancellation restitutes the current-generation pending as
    `sale_cancellation`); the cancellation's partial unique constraint on
    `(sale, product)` and the historical-versus-new movement matrix (a
    historical positive `sale_modification` may leave `P < 0` and is netted
    by `outstanding`); the
    pending-deduction cap on returns; **the prior-generation precision - a
    `receipt` linked to a closed-generation Sale is a physical entry of the
    current generation that keeps the commercial reference, never counts as
    `sale_return`, never alters that Sale's pending, and cannot double-count
    (`PriorGenerationReturnError` on the rejected path)**; **the separated
    return quotas - `record_sale_return` consumes only the pending, the
    linked entry only `prior_quota` bounded by `outstanding`, in
    entry-then-return, return-then-entry and interleaved order, with
    `EntryCurrentGenerationSaleError` for a Sale without net prior
    deduction and `EntryExceedsReentryQuotaError` for an exhausted prior
    quota, a negative pending capped by `outstanding`, and a real
    two-connection race that cannot duplicate a re-entry**; batch counting
    idempotency per `(operation_id, product)` (a racing replay cannot
    double-apply a count; a repeated Product in one batch has every row
    rejected as `conflict`; sequential and concurrent classification are
    identical, resolving only the matching constraint's `23505`); reconciliation (`balance_divergence`
    repairable only with a coherent chain; `chain_corruption`/`orphan_movements`
    are incidents, never auto-repaired); contention translation (`55P03`/`40P01`
    -> `StockContentionError`); the permission matrix (manual writes
    Administrator-only via `inventory.*`, sale-derived movements on sale
    permissions, availability without a codename); the cancelled-Sale
    semantics (the current-generation return is closed by the cancellation's
    zero pending, the closed-generation linked entry stays available with
    its quota, and the cancelled Sale is left untouched); and the concurrent *first*
    activation race, where no balance row exists to lock (two real
    connections, exactly one winner, the loser gets
    `StockControlAlreadyActiveError`, one `initial` movement, balance ==
    count == ledger sum, only that table's SQLSTATE `23505` translated and
    any other integrity error re-raised). Real PostgreSQL, like the
    receipt-numbering seam above.
11. Inventory administration UI (specified 2026-11 -
    `docs/ui-specs/inventory-admin.md`; shipped so far: the
    `stock_state`/`with_stock_state` parity and the Existencias list
    (ticket 01), the minimum - `set_minimum_level`, its own
    `STOCK_MINIMUM_LEVEL_CHANGED` row (the catalog's 30th action) and the
    Configurar expansion carrying the row-pair, inline-error,
    status-region and PRG contract every later panel reuses (ticket 02), the
    Entrada and Merma expansions riding that same contract
    (ticket 03; UIX-073 retired the redundant Corrección action and its route,
    while historical correction rows remain readable), the individual count
    page with its per-user draft
    contract (ticket 04), the Conteo masivo shelf walk with its
    Post/Redirect/Get result handoff (ticket 05, refined by
    UIX-026/BUG-027/BUG-028), the control lifecycle - the Activar control
    page, its frozen-balance bridge and the Desactivar control endpoint
    behind the shared dialog (ticket 06), integrity - the per-product
    verdict inside Configurar and the audited repair behind the shared
    dialog (ticket 07), the read-only ledger - the Movimientos list and
    the per-product Historial de existencias (ticket 08), the sidebar alert
    badge (ticket 09), the dashboard Existencias section (ticket 10), and the
    informational Vendor availability in the sale flow (ticket 11)): the
    required coverage is `stock_state`/`with_stock_state`
    parity over a value matrix (uncontrolled never inferred from a zero
    quantity, `min_level == 0` never `low`); Existencias columns, ordering,
    filters/search, `Último movimiento` from `MAX(StockMovement.created_at)`
    with no per-row query, `Sin control` with an empty balance, inactive chip
    and per-permission action visibility; row-expansion contracts and the PRG
    fallback; entry/loss kinds and physical signs, the semantic
    resulting-state pill of the Entrada, Merma and Conteo previews, the UIX-073
    retirement of Corrección (no trigger, no route, no filter option, while
    historical correction rows stay readable), and the inline "insufficient
    stock / frozen control / out-of-range quantity writes nothing" refusals;
    individual count reported against the server's balance, its UIX-083
    administrative grid, product summary and optional note, and the
    BR-032 `conflict` meaning only; batch counting with uncontrolled rows
    disabled, four result categories as badges, coloured summary counters, a
    successful POST answering 302 with a one-shot session-bound result token,
    a refresh rendering a clean GET with no second movement, no browser draft,
    applied fields cleared and editable, conflict/error values kept, the fixed
    four-column table, the compact negative-count error with its full tooltip,
    the red invalid input, and the preventive min/step/keydown attributes;
    count-draft isolation, key reuse and
    clearing, the clickable **Borrador** shortcut and the centered amber dot
    on the row's **Conteo** action; minimum audit on a real change with no
    write/no
    audit on a no-op
    and refusal without active control; the activation page's explanation and
    frozen-balance bridge, a reactivation keeping the minimum, an
    already-active Product (lost race included) rendering the explanation with
    no form, and deactivation freezing the row without deleting its ledger or
    minimum and writing no second audit row on replay; integrity verify under
    `inventory.view`
    with exactly one per-product verdict and its stored balance and ledger sum
    (including a no-balance orphan rendered as an empty value), the verdict's
    audit row with its actor and both numbers, and the check changing neither
    the balance nor the ledger; repair only under `inventory.adjust` on
    `balance_divergence`, behind the shared dialog, recomputing the balance
    from the ledger and reclassifying the row's state, while incidents render
    their explanation with no action and refuse the repair endpoint with
    `StockLedgerCorruptError` leaving everything untouched; both endpoints
    answering `403` on their own codename regardless of the trigger's
    absence; Movimientos read-only with the nine real kind labels
    (`sale_cancellation` included), the shared date rules and wording, the deterministic order
    (`created_at DESC, seq DESC, id DESC`) with a page boundary that neither
    repeats nor skips, the per-product history ordered by `seq DESC` alone
    with its balance/state header, dashes for absent values, and the
    Sale-reference link rule (`sales.view_all`, or own Sale plus
    `sales.view_own`, never a 404 link);
    badge only with `inventory.view` and only on full loads, at most one count,
    quiet at zero, its accessible label and no inventory query for a viewer
    without the permission - shipped with ticket 09 (in-shell staleness
    accepted, no polling/WebSockets); the dashboard Existencias section -
    Agotados, Existencia baja and the note "N productos con control activo"
    over the same controlled catalog-active population, each counter linking to
    Existencias with its filter, the section absent and uncomputed without
    `inventory.view`, one grouped query with no top-5, chart or period
    dependence, and its two alert counters handed to the sidebar badge so the
    page pays one inventory read - shipped with ticket 10; the operation
    message as the only toast; Vendor availability for controlled products
    only ("Disponible: N", "Agotado" at zero with adding disabled, no figure
    for an uncontrolled Product), the cart line and catalog sharing the real
    stock ceiling (UIX-064), the transient limit note, one read for the whole
    set, and the confirmation still rejecting a shortfall server-side -
    shipped with ticket 11; dashboard section ceiling 8 and full GET 13 before
    company identity (the badge shares the section read) pinned by the extended
    budget test, including the non-growth proof and the no-inventory-query
    proof for a viewer without the permission. Company identity ticket 01
    composed the name from configuration only and added no query, keeping the
    ceiling at 13. **Ticket 02 shipped (2026-11-16):** `company_identity()` now
    reads the `CompanyLogo` singleton once per full page, the pinned full GET
    ceiling is **14**, and the vendor-home baselines each gained that same one
    read (9 with no cart, 10 with an active cart) without growing with rows.
    **Documentation drift:** the historical `docs/spec-mvp.md` still records the
    pre-identity figure of 13; the operative full GET ceiling is **14**, pinned
    by `test_dashboard_query_budget.py` and explained in
    `docs/ui-specs/dashboard-admin.md`.
12. Sale hardening extension (ADR 0017, approved 2026-11): the Q5/Q8
    modification matrix and frozen-price-on-increase behavior; Q3
    new-line reconfirmation; Q2 modified-receipt indication (latest
    `SALE_MODIFIED` even when the Sale is later cancelled); Q6 shared
    write-action visibility versus endpoint/service for own/all, direct
    grants and revokes, plus `sales.create` inside `register_sale`; Q7
    conflict attempt (30-minute session state, opening does not consume,
    success/discard/expiry consume, incompatible structure does not
    prefill); Q9 local recovery copy and `SaleConfirmationAttempt`
    lifecycle, including the 12-hour Sale Cart TTL independent of the
    14-day Django session, the separate 12-hour local-copy TTL,
    session/cart/local-copy expiry as different events, the lease/lock
    proof, late-request abort, actor/key
    association, attempt retention (`pending` never deleted, confirmed 90
    days after resolution, failed one year with the key reserved only while
    the row exists), logout recovery by actor, structural versus commercial
    restore validation, no acknowledgment state (ADR 0018 / UIX-070), and no
    duplicated stock, Receipt or audit on replay; Q10 `updated_at`; and the
    31 December / 1 January receipt-year
    boundary in `America/Bogota`. Lock/constraint/composite-FK seams run
    against real PostgreSQL.
13. Company identity (ADR 0019, approved 2026-11-15; authority
    `docs/ui-specs/company-identity.md`). Ticket 01 (2026-11-15) shipped the
    name contract and the visible surfaces; ticket 02 (2026-11-16) shipped the
    singleton, version metadata, one-write-path service, public/master views,
    cache, permission and audit rows; ticket 03 (2026-11-16) shipped the
    Empresa page and its raster editor; ticket 04 (2026-11-16) shipped the
    shape selector and previews, the shape-only regeneration with
    `expected_version` and its conflict, the last-saved-wins image replacement
    and the logo removal behind the shared dialog; ticket 05 (2026-11-16)
    shipped the shared receipt identity header; ticket 06 (2026-11-16) shipped
    the retention prune and the manual orphan cleanup; ticket 07 (2026-11-16)
    shipped the browser-only SVG inspection, validated serialization and 1024
    rasterization with honest quality; ticket 08 (2026-11-16) shipped the
    "Empresa" module in the Auditoría query.
    **Shipped ticket 02 coverage:** the fixed-UUID singleton,
    `CheckConstraint` and seeded row; `CompanyLogoVersion` real names/token/
    `created_at`; the permission seed (32/28) and its `CompanyLogo` anchor; the
    service's permission and image contract (PNG/JPEG/WebP, 5 MB, square
    512-1024, animation, transparency, metadata strip) and the three shape
    masks; partial-write cleanup, database rollback leaving orphan files,
    retry with a fresh token, suffixed real names, two consecutive versions;
    the public versioned display/small responses with the fresh/394-day/
    395-day/404 cache rules; the protected master (`private, no-store`); the
    public-only superuser exemption; sidebar/login logo-or-initial markup; the
    one-read `company_identity()` and the 14-query dashboard ceiling.
    **Shipped ticket 03 coverage:** the `company:identity` page, its
    ADMINISTRACIÓN entry (visible only with `company.manage_logo`, absent for a
    Vendor and after a revoke, full navigation because the page owns the local
    Cropper bundle), the read-only name and the no-logo/current-logo states,
    the master-backed initial editor and the chosen-file cropper, the fixed
    square selection and `selection.$toCanvas` export, the image-only
    keyboard/button move and zoom, explicit teardown (canvas removed, source
    restored, keydown removed, object URL revoked, file input cleared), the
    browser-side 128/256 raster-quality thresholds with the honest server
    disclaimer, the HTMX `200` feedback that leaves the cropper and file in
    place, `403` authorization, `200 + HX-Redirect` success, and the no-JS
    `400` full page / `302` redirect fallback whose error path does not
    repopulate the file input.
    **Shipped ticket 04 coverage:** the three-shape selector (enabled with a
    logo, disabled and submitting the hidden circular default without one), its
    64 px side-by-side three-shape previews and the Alpine support previews;
    the shape-only service that reads the stored master, writes a self-contained
    version and audits `shape` without a second `logo` row; the no-op that
    writes no version or audit; `expected_version` compared after the
    singleton lock with a sequential stale rejection, a real two-connection
    race where exactly one change wins, the conflict feedback naming the
    current identity and its full reload action (`200` HTMX / `400` no-JS),
    with the current names and files untouched, plus the stale-form validation
    when the field is absent; the image replacement that
    applies the chosen shape and ignores a stale `expected_version`; the
    missing/corrupt master and storage failures that keep the previous
    identity; and removal behind the shared dialog (PRG `302`,
    `200 + HX-Redirect`, `405` on GET, `403` for a Vendor, a no-logo no-op)
    that clears the current fields, resets `updated_at`, returns the shape to
    circular, audits `logo` (`vN -> ""`) plus `shape` only when it changed,
    and retains every version row, file and still-working versioned URL.
    **Shipped ticket 05 coverage:** the shared receipt header on all four
    receipt surfaces named by the spec (the Vendor in-shell receipt, the
    post-registration page, the print-only copy of the Administrator detail
    and the standalone Administrator receipt; the confirmation-result screen
    reuses the same body): the current display logo at 64 px on screen and
    24 mm in print, `alt=""` and the self-hiding failed image, the name,
    number and issue date in one right-hand block with no duplicate
    number/date rows, the `Cliente:` client row, and the name alone without a
    logo or decorative initial; a Sale registered before the logo was stored
    reads the identity current at render, not a snapshot.
    **Shipped ticket 06 coverage:** `apps/company/tests/test_pruning.py` pins
    the version past retention losing its row and three files while the current
    version keeps both; the version inside the window and the one exactly at
    395 days; the expired current version never pruned; the partial prune whose
    failed file deletion keeps the row and names, with a direct retry that
    tolerates the files already gone and a later save that retries it; the
    untouched audit trail; a missing singleton row
    pruning nothing; the prune scheduled in `on_commit` after a save and after a
    removal, with both no-op paths scheduling nothing; removal inside retention
    keeping the versions and their old URL
    `200`; the pruned URL answering `404 no-store`; and, for
    `cleanup_company_logo_orphans`, the unreferenced token deleted while the
    current/referenced one is kept, `--dry-run` reporting without deleting, the
    non-UUID directory skipped, a fresh deployment without a logo root reporting
    zero tokens, the no-logo cleanup, a missing singleton aborting, a nested
    entry inside a token keeping the directory, a failed deletion kept and
    reported, an
    unsupported `listdir` backend and unverifiable references (missing current
    version row or a name outside its token) aborting with nothing deleted, and
    the command translating that refusal to `CommandError`.
    **Shipped ticket 07 coverage:** `apps/company/tests/
    test_identity_page.py` pins the browser-only SVG seam without adding a
    JavaScript harness: the four-format `accept`, the server-owned
    `data-max-bytes` and the copy that declares the browser conversion;
    `DOMParser` with `image/svg+xml`, `parsererror` and the
    `<!DOCTYPE`/`<!ENTITY` rejection; the fifteen active elements; `on*`
    attributes; the `href`/`xlink:href` rules (internal `#id` refs, data
    PNG/JPEG/WebP only in `<image>`, no `<a>` with href); CSSOM inspection
    (`CSSStyleSheet`, `replaceSync`, `CSSRule.IMPORT_RULE`, `image(`,
    `image-set(`, external `url()`, `javascript:`, `expression(`); the
    `fill`/`stroke`/`filter`/`clip-path`/`mask`/`marker-*`/`cursor`
    references; the 5 MB, 1,000,000-character, 5,000-node and 20,000-px limits
    on every `<svg>`; `XMLSerializer` and the validated-DOM blob; the
    1024 x 1024 canvas with `drawImage`, `contain` and `toBlob`; the exact
    "SVG rasterizado a 1024 px." message and the embedded-bitmap warning; and
    the Spanish read/parse/structure/limit/CSSOM/rasterization errors. At the
    HTTP boundary, a directly posted SVG is rejected with no version row, file
    or audit row, and the server validates only the PNG.
    **Shipped ticket 08 coverage:** `apps/audit/tests/test_company_module.py`
    pins the sixth module surface (`company` maps to `company.companylogo`,
    the control renders the "Empresa" option and its selection survives),
    the filter keeping only company rows while another module excludes them,
    the affected record resolving to "Identidad de la empresa" with a link to
    `company:identity` only for an actor holding `company.manage_logo` (and an
    `audit.view`-only actor seeing the label unlinked), the link marked
    `hx-boost="false"` because the Empresa page ships its Cropper bundle in
    `<head>` and a boosted `#main-content` swap would never load it, a
    fabricated id rendered as its own UUID instead of the identity label, the
    logo change reading "Logo actualizado" / "Logo eliminado" in the pure
    display helper and over HTTP with `vN` tokens, paths and file names absent,
    a stored path masked even when a row carries one, the readable shape
    before/after ("Cuadrada → Redondeada"), the `Logo` / `Forma` field labels,
    and one row per changed field preserved as two rows.
    `apps/company/tests/test_audit_module.py` closes the acceptance path at the
    real writer: an upload, a shape-only change and a removal produce four
    rows, the logo wording and shape labels render, the author appears, no
    `vN` or `.png` reaches the screen, and a shape request equal to the stored
    one adds no row. The existing module-filter suite seeds the company row
    with the fixed singleton id and keeps the stored-UUID assertions for every
    other surface. No inventory classification changes.
    **Shipped BUG-101/UIX-101 coverage (2026-11-17):**
    `apps/company/tests/test_identity_page.py` pins the early rejection path
    (`data-max-bytes`/`data-min-side`, help with the 256 px minimum, visible
    `#company-logo-file-error` alert, `.svgz`/format before weight, size before
    decoding, `naturalWidth`/`naturalHeight` before `initCropper`, exact
    messages, red picker border, cleared input and re-locked actions); the drag
    fix (transparent `cropper-handle action="move"`, non-movable fixed
    selection, `initial-center-size="contain"`, `grab`/`grabbing` CSS); the
    proportional SVG raster and its 8192 px cap; the server-owned shape-class
    JSON applied to the selection mask; the 150 ms debounce and 128 x 128
    preview thumbnails while the 1024 x 1024 export stays save-only; and the
    hidden/restored preview image without a logo. The old 128/256 quality bands
    are gone: under 256 is now rejected before the cropper.
    **Shipped UIX-102 coverage (2026-11-17):** the same suite pins the single
    client error slot (including SVG errors routed through `rejectFile`), the
    red field background and its clear-on-click, the pending-URL/decoded-source
    swap that keeps the current cropper or placeholder visible, the invisible
    canvas revealed after `cropper-image.$ready()`, the `setDirty(false)` before
    submit with `refreshDirty()` on rejection, and the shared success banner
    (`data-auto-dismiss="4000"`, close control and `x-init="start()"`).
    **Shipped UIX-103 coverage (2026-11-17):** the same suite pins the empty
    rest state with a stored logo (placeholder visible, editor/controls hidden,
    no startup `initCropper` and none in `resetEditor`), the same rest state
    after a successful save, the `mt-1.5` error / `mt-1` help spacing, and the
    "Quitar logo" trigger rendered in the summary before the form with one
    shared-dialog trigger.
    **Shipped UIX-104 coverage (2026-11-17):** the same suite pins the three
    `data-shape-preview-img` card images (master with a logo, hidden plus gray
    `data-shape-preview-placeholder` without one), the shared
    `setPreviewSource` update paths for the shape cards, and the
    `restorePreviews` master/placeholder restoration; the browser check
    confirmed the three cards and lower previews update to the same dataURL
    while the "Logo actual" summary stays unchanged, and Cancel restores them.
    Required coverage across the whole capability:
    the name contract
    (default `Snacksales`, production `Snacho's`, normalization, invalid value
    raising `ImproperlyConfigured`, first-alphanumeric initial, one
    `company_identity()` composition point, no template reading
    `COMPANY_NAME`); the sidebar/drawer, login, four reset screens, four receipt
    surfaces and page titles rendering the configured name with no visible
    `SnackSales`; the `CompanyLogo` fixed-UUID singleton and
    `CompanyLogoVersion` real file names/token/`created_at`; service-only
    writes and no Admin registration; server-side validation/processing
    (formats, square 512-1024, animation, fully transparent, metadata strip,
    shape mask); SVG structural inspection and browser rasterization never
    reaching the server; real storage names being stored rather than assumed;
    partial write failure, transaction rollback, retry after orphan, name
    collision, two consecutive replacements, and the existing singleton
    remaining untouched on every failure; removal retaining prior versions and
    metadata until retention; the deterministic 395-day prune keeping metadata
    when any file deletion fails; `cleanup_company_logo_orphans` with dry-run
    and current/referenced exclusions; the public versioned view and protected
    master; dynamic `max-age` bounded by remaining retention and `no-store`
    at expiry; the `company.manage_logo` permission matrix and 32/28 catalog
    counts; `COMPANY_LOGO_UPDATED` one row per changed field with no image
    bytes and the "Empresa" audit module; Cropper 2.3.1 loaded locally with
    fixed selection, image move/zoom, `selection.$toCanvas` export (never
    `canvas.$toCanvas`), keyboard/touch controls and explicit teardown with
    object-URL revocation; HTMX validation/domain `200` feedback, auth `403`,
    success `200 + HX-Redirect`, and the no-JavaScript `400`/`302` fallback;
    and the template/title inventory (43 shell blocks, base composition, six
    independent pages, two email templates, sidebar, receipt, technical
    identifiers preserved).
14. Administrator dashboard daily trend (ADR 0020, approved 2026-11-18;
    authority `docs/ui-specs/dashboard-admin.md`; **tickets 01-05 shipped and
    accepted in a browser on 2026-11-18**). Ticket 01 shipped the daily count
    in the aggregation and the table; ticket 02 shipped the vendored Chart.js
    4.6.1 asset (`chart.umd.min.js` with `README.md`, `LICENSE` and
    `SHA256SUMS`), the synchronous `static/js/charts.js` helper, the
    server-built payload (`apps/reports/chart.py`) and the interactive chart
    with its HTMX lifecycle; ticket 03 shipped the fixed bar selection, the
    `aria-live="polite"` readout with its server-formatted date/amount/count
    and its day link copied from the matching table row, plus one accessible
    "Ver ventas del día" link per table row; ticket 04 shipped the permanent
    `Máx.`/`Últ.`/`Sel.` labels with the selected > maximum > last collision
    priority, the server-rendered maximum/last summary line (`TrendSection.peak_bucket`
    keeps the earliest day on a tie; `last_bucket` includes a zero today), the
    payload's server-computed `peak_index`, the external HTML tooltip clamped
    inside the chart region, the 180 ms arrival animation disabled under
    `prefers-reduced-motion`, and the already-present 44 px (`min-h-11`)
    readout target and X-axis auto-skip now pinned by tests. UIX-105 (2026-11-18)
    retired the below-480 px selected-only rule (all three labels are
    candidates at every width; the collision rule yields the one that does not
    fit), made the maximum/last summary `sr-only` instead of a visible second
    line, replaced the lone variation dash with a sentence, put
    every KPI, the chart and both rankings in the same white card in all three
    periods, reduced the cancelled-Sales caveat to one legend beside the period
    chips, and added the pointer cursor plus hover bar colour. BUG-107/UIX-107
    (2026-11-19) then made that sentence "Sin datos del período anterior" and
    removed the signed delta from the state (no base means no movement to
    state), gave a real rise emerald text and a real fall red text while a real
    zero stays gray, added the average card's own comparison against the
    previous window's average so the third card keeps the same height in every
    period, right-aligned the rankings' numeric headers/cells with
    `tabular-nums` and `divide-y divide-gray-100` rows, and pinned the
    Back/Forward contract: `hx-history="false"` on the dashboard root, the
    shell's `hx-history-elt` on `#main-content`, a `syncUI()` pass on restore,
    and no second reload after a fresh history cache miss. BUG-109/UIX-109
    (2026-11-19) then closed the migration gap: the dashboard purges its own
    legacy htmx cache entries on render (htmx does not delete an entry saved
    before `hx-history="false"`), and a cache-miss restore adopts the response
    main's `data-page-title`/`data-active-nav`/cart flags before `syncUI`, so
    the header and sidebar never keep the previous page. UIX-110 (2026-11-19)
    first kept the chart mounted across a period change; BUG-110/UIX-116
    (2026-11-20) removed its two visible seams (`chart.update('none')` and the
    reserved height), and BUG-112/UIX-118 (2026-11-20) replaced the
    whole-content period swap and its `hx-preserve` move with the
    Administrator-only `accounts:dashboard_periods` fragment: the summary,
    rankings and trend data are OOB-swapped, the chart card/canvas are static,
    and the data bootstrap boots in the swap task when the document is already
    complete (DOMContentLoaded only on a full page). The dashboard card border
    moved to `border-gray-300`. Ticket 05 shipped
    the degradation path: the chart region carries `hidden` and is revealed
    only by a bootstrap that has a runtime, while since BUG-110/UIX-116 an
    empty placeholder reserves its height and the readout is already in the
    flow (so a no-JavaScript page still shows neither an empty canvas nor an
    unanswerable invitation, and mounting the chart does not grow the card), a
    `<noscript>` message states that the chart needs JavaScript and points at
    the "Ver los valores por día" disclosure, the shell's `html:not(.js)` rule
    hides the placeholder/readout (BUG-111/UIX-117: a `<noscript><style>`
    became a real stylesheet when htmx parsed the swapped response inside its
    scripting-disabled template), a missing helper or a failed,
    timed-out runtime (`SnacksalesCharts.load()` gives up after 10 seconds)
    shows `[data-trend-chart-fallback]` and hides the chart surfaces again, and the
    executed browser checklist (Chrome over CDP, no repository harness) covered
    direct load, hover on the first/middle/last bar, touch and click selection,
    the readout and its copied day link, selected = maximum with one `Sel.`
    label, 31 days at 360/390/412 px without horizontal scrolling or X-label
    overlap, the keyboard disclosure and day links, period change,
    Back/Forward, sidebar navigation, JavaScript disabled and a blocked
    Chart.js; the checklist, its results and the evidence location are recorded
    in the UI spec. The guarantees to protect: the daily count and amount come
    from the same grouped row and cover `active`/`modified` only (cancelled
    Sales are excluded from every sales figure); the
    payload and the accessible table agree on the shared day/amount/count
    fields (`amount`, `amount_label`, `count`, `count_label`) while
    `long_label`, `short_label`, `peak_index` and `y_ticks` serve the chart
    only; the payload carries no URL, and the table's Django-rendered day links
    are the only navigation; the readout copies the matching row's `href`,
    hides its link when the row has none, and the table stays passive (row
    clicks and rows carry no selected state); the vendored Chart.js path is the
    only chart runtime, travels in the canvas's `data-chart-src`, is fetched
    only through `SnacksalesCharts.load()` and appears on no Vendor screen; the
    helper is a synchronous head script that declares no library and installs
    exactly one `htmx:beforeCleanupElement` listener; `load()` is memoized and
    bounded, each chart releases `Chart.getChart(canvas)` before creating, a
    canvas disconnected before the load resolves aborts, and the old
    no-canvas/no-script assertion is replaced by this contract, never deleted
    without replacement; the canvas has `role="img"`, its accessible name and
    description and no tab stop, while the table with its headers and per-day
    links remains the keyboard path; the permanent labels are best-effort and
    their values always survive in the summary, the readout or the table;
    `hoy`, the first day of `mes` and the empty window render no chart; the
    query budget stays 14/8 with exactly one trend query; and the browser
    checklist still covers label collision, tooltip edges and HTMX navigation
    on every change. No Playwright, Selenium or JavaScript harness is added to
    the suite.
15. Production settings and static build (2026-11-18): `prod.py` in
    `production` and `local-production-test` modes (forced `DEBUG=False`,
    secret/host/email/HTTPS/HSTS validation, wildcard and local-host
    rejection, `DATABASE_URL` without `POSTGRES_PASSWORD`, HTTPS direct and
    proxy cases); `build.py` as collectstatic-only with a guard, dummy
    database and no SMTP; WSGI/ASGI requiring an explicit settings module;
    manifest+gzip static files generated in the Docker build and served by
    WhiteNoise without a static volume; `check --deploy` local HTTP warnings
    documented separately from production-HTTPS errors; development and test
    settings unchanged.
16. Site icon and error surfaces (ADR 0022, approved 2026-11-23; authority
    `docs/ui-specs/error-pages.md` and `docs/ui-specs/company-identity.md`):
    the site-icon three-variant
    generation (32 PNG, 16/32/48 ICO, 180 Apple Touch), real storage names,
    six-file write, prune/orphan reference coverage, idempotent backfill with
    full-SHA-256 deterministic names, collision integrity error, rollback +
    failed-cleanup retry, full-SHA-256 ETag with `304` only on identical
    representation, remaining-retention `max-age`, near-expiry and expired
    versions, stable `/favicon.ico`, monogram and static fallbacks for all three
    variants, and no per-page additional query. The error side covers 400/403/
    404/500 and CSRF, zero-query rendering (including a simulated database
    outage), no shell/Tailwind/Alpine/HTMX/CDN, no technical leakage, the
    neutral 404 without converting 403, `DEBUG=True` technical pages, the `/`
    dispatch matrix, `LOGIN_URL` resolution, the HTMX login-redirect middleware
    and its exact exemptions, and the minimal global error layer. The 403
    direct-response normalization, 405 page, proxy pages, media view and Group
    3 gaps are **not** covered because they are out of scope. Browser-only
    behavior uses the manual checklist; no Playwright/Selenium harness is added.
    **Ticket 01 shipped (2026-11-24):** `LOGIN_URL = "accounts:login"` is the
    single correction for the thirteen protected views that used Django's
    default login path, and `/` is a non-permanent `root` redirect to
    `accounts:dashboard` - resolvable, so the technical-superuser boundary
    answers `/admin/` instead of the resolver answering 404. The five
    principals, the real resolution of the login destination and the unchanged
    native `next` parameter are pinned in
    `apps/accounts/tests/test_auth_routing.py`.
    **Ticket 02 shipped (2026-11-24):** `CompanyLogo` and `CompanyLogoVersion`
    carry the three Site icon names (migration `company.0003`, empty for
    existing rows); the existing logo write path generates the 32 PNG with the
    current shape, the 16/32/48 ICO with each frame masked at its own size and
    the 180 Apple Touch icon from the unshaped master at 80% over opaque white,
    then writes the six files under a fresh token and captures their real
    names. A storage failure deletes every file the attempt wrote and leaves
    the previous identity intact; a database failure leaves an unreferenced
    token the orphan command can remove. The prune knows all six names, and the
    reference check requires all six to be non-empty exactly as
    `docs/ui-specs/company-identity.md` section 8.6 states: a pre-ADR-0022 row
    without Site icon names keeps the manual orphan cleanup closed until it is
    backfilled or pruned. `company:site_icon`
    (`/empresa/icono/<version>/<variant>/`) serves only a stored 32/ICO/Apple
    Touch asset or an uncacheable 404, never the master, a monogram or the
    static fallback; its cache is bounded by the version's remaining retention
    and its ETag is the `logo` state plus the full SHA-256 of the exact bytes,
    so a `304` only matches the current representation. `CompanyIdentity`
    exposes the three versioned URLs from the same single singleton read, and
    the shell, login and four reset pages link them through
    `templates/components/site_icons.html`; a legacy logo exposes no URL until
    the backfill. The public versioned route joins the superuser exemption.
    **Ticket 03 shipped (2026-11-24):** `company:site_icon_current`
    (`/empresa/icono/actual/<variant>/`) reads the singleton once and serves the
    current stored Site icon, the generated monogram without a logo or with a
    legacy logo, and the committed static fallback on a database, storage or
    FreeType/Pillow failure; `company:favicon_ico` (`/favicon.ico`) serves the
    current ICO with no redirect. `apps/company/monogram.py` renders the three
    monogram variants from `COMPANY_NAME` with `ImageFont.load_default(size=...)`
    and a FreeType check, without the ORM. The static assets live in
    `static/company/site-icon/` and are read through `staticfiles_storage` and
    the static finders, never the logo storage; a missing one answers `404
    no-store`. The ETag is the full SHA-256 plus `logo`/`monogram`/`fallback`;
    logo and monogram use `no-cache` and may answer `304`, the error fallback
    uses `no-store` and never does. Both routes join the superuser exemption
    and, since ticket 09 (2026-11-25), the HTMX login-redirect exemption.
    `templates/components/site_icons.html` composes its hrefs from
    `CompanyIdentity` (versioned URLs or the stable route), so the tab shows
    the monogram before the backfill.
    **Ticket 04 shipped (2026-11-24):** `backfill_company_logo_site_icons`
    (`--dry-run`) repairs a legacy logo without a new upload. It derives the
    three variants from the current master and shape, writes them under the
    current version token with deterministic full-SHA-256 names, and updates
    the three names in the singleton and the current version row in one
    transaction. It preserves `version`, `created_at` and `updated_at`, writes
    no audit row, reuses a matching deterministic file, refuses a file with
    different bytes or an alternative storage name as an integrity error, and
    on a database failure deletes only what that run wrote; a failed cleanup
    leaves the deterministic files for the next run to reuse. A complete
    identity (a previous run or a logo written by the normal save path) is left
    untouched, so its existing Site icon files are never orphaned; the no-op is
    name-based, so lost files are a storage incident, not a backfill case. The
    three Site icon FileFields widened to 255 characters (migration
    `company.0004_extend_site_icon_name_length`) because the full digest does not
    fit the default 100. The stable route switches from
    the monogram to the logo and the versioned URL from `404 no-store` to
    `200`. The error pages that link the stable route shipped in ticket 06.
    **Ticket 05 shipped (2026-11-24):** the Empresa page's existing "Vistas
    previas" card renders the current Site icon at 16 and 32 px
    (`data-site-icon-preview`, outside the form). The 16 px figure uses the
    ICO's 16 frame and the 32 px figure the PNG; with a complete Site icon set
    they are the versioned URLs, and without a logo or with a legacy logo the
    stable monogram route. `setPreviewSource` updates both sizes with the same
    128 px crop `dataURL` used by the shape cards, `restorePreviews` returns
    each size to its `data-site-icon-stored-src`, and Alpine keeps the shape
    classes in sync for the crop in progress. Cancel, a rejected file and a
    reset restore the stored representation; the "Logo actual" summary is
    never replaced by an unsaved crop, and the shape is definitive only when
    the logo is saved. The page keeps one form, one save endpoint and no new
    permission. `TestSiteIconPreview` pins the markup, the no-logo and legacy
    monogram, the versioned ICO/PNG URLs, the shared dataURL, the restoration
    path and the single form.
    **Ticket 06 shipped (2026-11-25):** the standalone 400/403/404 pages and
    their database-free identity. `apps/company/static_identity.py` is the leaf
    that normalizes `COMPANY_NAME` and computes the initial without importing a
    model, the storage or the ORM; `company_identity()` now composes that same
    static part, so the name and initial cannot drift between normal pages and
    error pages. `config/error_pages.py` owns the approved copy table and the
    three handlers, renders `templates/errors/error_page.html` through
    `render_to_string` with a plain context and never passes `request`, and
    returns the matching status. `config/urls.py` wires `handler400`,
    `handler403`, `handler404` and `handler500`; the CSRF view is wired through
    `CSRF_FAILURE_VIEW` in the base settings because Django invokes it from the
    CSRF middleware. The document has one `h1`, the code as secondary text, one
    "Ir al inicio" link to `/`, `lang="es"`, `noindex`, inline CSS, AA contrast,
    :focus-visible, 44 px targets, no animation/transition, no shell or
    frontend asset and no logo image; it links the stable Site icon route and
    `/favicon.ico`. `tests/test_error_pages.py` pins the normalized static
    identity and its zero-query/outage behavior, the three copies, the
    one-`h1`/one-action document, AA contrast, shell/CDN independence,
    zero-query handler rendering, the simulated database outage, exception and
    path hiding, 404 neutrality without 403/404 conversion, the real URLconf
    wiring, a real 404 and `PermissionDenied` 403, the unchanged direct
    `HttpResponseForbidden` from the superuser boundary, and `DEBUG=True`
    keeping Django's technical 404 and 400. Django 6.1 has no technical 403
    page, so a `PermissionDenied` uses the custom 403 in every mode, and it
    routes `MultiPartParserError` to `handler400` even in `DEBUG` while
    `BadRequest`/`SuspiciousOperation` keep the technical page; both framework
    exceptions are documented rather than patched with a `DEBUG` branch.
    **Ticket 07 shipped (2026-11-25):** `ERROR_PAGES[500]` carries the approved
    copy, `server_error` accepts Django's two call shapes (request alone from
    `handle_uncaught_exception`, request plus `exception=` from
    `get_exception_response`), and the 500 joins the same zero-query document
    matrix and the simulated database outage. When the template, the URL
    resolver or the static identity fails, the handler answers
    `SERVER_ERROR_FALLBACK_HTML`, an inline Spanish document with the generic
    message, a literal `Ir al inicio` link to `/`, and no Site icon link,
    template loader, URL resolver or ORM; the internal failure goes to the
    module logger and Django still logs the original exception in
    `django.request`. `tests/test_error_pages.py` pins the template-failure
    fallback, a real `ROOT_URLCONF` with no routes, a failing static identity,
    the fallback's zero queries, literal exit and absence of Site icon links,
    the original-exception log in both the normal and the fallback path, the
    handler's own error log, the four-handler wiring and `DEBUG=True` keeping
    Django's technical 500.
    **Ticket 08 shipped (2026-11-25):** `CSRF_FAILURE_VIEW` points to
    `config.error_pages.csrf_failure`, which renders the same standalone
    document with its own `CSRF_FAILURE_PAGE` copy ("Tu sesión o el formulario
    venció" / "Recarga la página e intenta de nuevo." / "Error 403"), discards
    the technical `reason`, keeps the plain request-free context and performs
    no query. The answer is a real 403, never a 200 or a 400; an `HX-Request`
    rejection carries `X-CSRF-Failed: 1` for the global layer, while a native
    rejection does not. `tests/test_error_pages.py` pins the native page, the
    HTMX marker, the absence of `reason`, path and technical copy, zero queries,
    the simulated outage, `DEBUG=True` keeping the branded page, the settings
    wiring and a real POST without a token through `enforce_csrf_checks`.
    **Ticket 09 shipped (2026-11-25):** `apps/accounts/middleware.py` adds
    `HtmxLoginRedirectMiddleware`, registered after `AuthenticationMiddleware`
    and `MessageMiddleware`. Its `process_view` answers an anonymous request
    carrying `HX-Request: true` to a non-exempt view with `200`, `HX-Redirect`
    to `reverse("accounts:login")` and `Cache-Control: no-store`; the protected
    view never runs, so a rejected POST leaves no side effect. Native requests
    keep `login_required`'s `302`. The public exemptions are one shared
    `PUBLIC_EXEMPT_URL_NAMES` (the six auth endpoints and `company:logo`,
    `company:site_icon`, `company:site_icon_current` and
    `company:favicon_ico`), plus the `admin` namespace, static assets served
    before resolution and the media prefix in `DEBUG`; `company:logo_master`,
    `company:identity`, `accounts:my_profile`, `accounts:dashboard` and
    `sales:create` are not exempt. A session that still carries
    `_auth_user_id` queues
    `messages.warning("Tu sesión expiró. Inicia sesión de nuevo.")`, which the
    login banner renders amber and keeps until dismissed; a first anonymous
    request queues nothing.
    `apps/accounts/tests/test_htmx_session_expiry.py` pins the anonymous
    GET/POST redirect, the absent POST side effect, the native `302`, every
    exemption by route name and real URL, the five protected surfaces, media
    with `DEBUG` on and off, the `process_view` short-circuit, the resolver
    coverage and the expired-session notice;
    `apps/accounts/tests/test_login_flash_messages.py` keeps the banner
    lifecycle. The browser checklist (2026-11-25, Chrome against the
    development container) confirmed htmx performs a full navigation to
    `/login/` (no `?next`, no blank `#main-content`, no login inside the
    shell) and the amber notice is visible.
    **Ticket 10 shipped (2026-11-25):**
    `templates/components/htmx_error_layer.html` is included once by
    `templates/base.html` outside `#main-content`. Its `htmx:responseError`
    listener navigates a page-level GET (the request's original
    `requestConfig.target` is `#main-content`, not a
    `hx-select="unset"`/`hx-swap="none"` fragment and not a `HX-Retarget`
    rewrite) to `xhr.responseURL`, leaves a fragment 4xx to its flow, and shows
    the approved HTTP notice for a fragment 5xx; `htmx:sendError` and
    `htmx:timeout` show the approved network notice; `htmx:afterRequest`
    reloads on `X-CSRF-Failed: 1` and hides only the network notice after a
    successful request. One reused notice node (`role="alert"`,
    `aria-live="assertive"`, real "Recargar"/"Cerrar" buttons at 44 px) is
    mounted inside the open confirmation dialog's panel and moved back to the
    shell host on close, so `x-trap.inert` never makes it inert. "Recargar" is
    `window.location.reload()` behind a one-shot flag and never repeats the
    failed POST. `htmx.config.responseHandling` is untouched and the existing
    loading bar remains the only one. `tests/test_htmx_error_layer.py` pins the
    inclusion, the one notice, the four listeners, the page/fragment
    categories, the HTTP and network notices, the CSRF reload, the
    network-only hide, the dialog mounting and the absence of a
    `responseHandling` override; the manual browser checklist (2026-11-25,
    Chrome against the development container with route interception) confirmed
    the page-level 404/500 navigation, fragment 4xx/5xx (including a
    `HX-Retarget` 4xx), the `sendError`/`timeout` notice, the network-notice
    hide vs. the 5xx notice persistence, CSRF reload, dialog notice and
    keyboard dismissal.
17. Production deployment seams. `tests/test_health.py` pins the liveness
    (zero queries) and readiness (`503` on `DatabaseError`) split, `no-store`,
    the explicit `405` for non-GET (including with CSRF enforcement) and the
    boundary exemptions. `apps/products/tests/test_photo_serving.py` pins the
    authenticated media route: anonymous and permissionless callers `404`, the
    product and sale permission union, the technical superuser's single
    Admin-thumbnail exemption, a missing file `404`, a crafted
    `Product.photo` traversal `404`, the company logo unreachable and
    registration only when `DEBUG` is off.
    `apps/products/tests/test_validators.py` pins the image hardening
    (decompression bomb, the 40 MP ceiling, animated rejection, the preserved
    5 MB/JPEG-PNG-WebP contract and the canonical messages).
    `tests/test_prod_settings.py` pins `CONN_HEALTH_CHECKS=True` with
    `CONN_MAX_AGE=60`. The production image and stack acceptance must build the
    image, start Caddy, API and PostgreSQL, verify no host 8000, proxying,
    compiled statics, login+CSRF, media/logo access, a PostgreSQL outage
    (liveness stays up, readiness `503`, no API restart) and volume
    persistence across `down`/`up`.
    `ops/backup/tests/local_restore_test.sh` is the backup round-trip seam:
    dump plus media, checksums, decryption, restore to a temporary database and
    media directory, matching rows and a byte-identical media tree, the
    missing-artifact/key/recipient failures, the production-database restore
    guard and the missed-run check. Tailwind has no JavaScript harness: verify
    it by rebuilding and checking the rendered pages and compiled selectors.

---

## 12. TDD

TDD is expected for:
- Any new business rule (`BR-00x`) or price-resolution edge case.
- The sale lifecycle state machine (`active` → `modified` | `cancelled`).
- The cancellation restitution (`sale_cancellation`), its idempotency and its
  concurrency, and the modification's `max(0, min(R, P))` cap (ADR 0021).
- `ReceiptSequence` numbering logic (concurrency-sensitive code deserves a
  failing test for the race condition before the fix).
- The PriceList lifecycle and its 5-active quota (the concurrent-quota race,
  like receipt numbering, deserves a failing test for the race before the fix).

TDD is optional (but tests are still required before merging) for:
- Simple CRUD views with no business logic beyond form validation.
- Template/markup-only changes.

Write the test first when the expected behavior is unambiguous from
`docs/PRD.md`. When the behavior is still being discovered/discussed, prototype
first, then backfill tests before considering the work done.

---

## 13. Code Quality

- **Type hints**: on all public functions/methods, modern syntax only
  (`X | None`, `list[str]`, `dict[str, Any]`) - no `Optional[X]`/`Union[X, Y]`.
- **mypy strict** with `django-stubs` (see `pyproject.toml`). Code that
  fails type checking must not be committed.
- **Docstrings**: Google-style on public modules/classes/functions,
  explaining *why*, not mechanically restating the signature.
- **ruff** governs linting and formatting (`ruff check .`, `ruff format .`).
  Do not suppress a rule without an inline comment justifying it.
- **Naming**: snake_case modules/functions, PascalCase classes,
  UPPER_SNAKE_CASE constants, `is_`/`has_`/`can_` for booleans. Avoid
  generic names (`helpers.py`, `utils.py`, `manager.py`) - name things
  after the domain concept they represent.
- **Monetary values**: prices are integer Colombian pesos (COP) -
  `PositiveIntegerField` in models (`PriceListItem.price`), `int` in Python,
  and `int | str` at the pricing service boundary: whole-peso strings like
  `"1250"` and `"1250.00"` are accepted, while `float` and `Decimal` are
  rejected outright - fractional values are rejected, never rounded or
  truncated (BR-011). Never `float` for prices or totals. Where totals do not
  derive from prices, prefer `Decimal`; no money value is ever a float.

---

## 14. Git

- **Conventional Commits**, written in English regardless of the language
  used in the conversation that produced the change (consistent with the
  English ubiquitous language in `CONTEXT.md`):

```
feat(sales): add atomic receipt number generation
fix(pricing): fall back to default price list when item is missing
refactor(accounts): extract permission catalog into a registry
test(sales): cover vendor cannot cancel another vendor's sale
docs(adr): record mutable sale lifecycle decision
chore(deps): add django-htmx
```

- Branching: trunk-based with short-lived feature branches
  (`feat/sale-cancellation`, `fix/price-fallback`) merged via pull request.
  Full Git Flow is not justified at this scale - **flagged as a default
  recommendation, not an explicit business/team decision yet.**
- Each commit leaves the repo in a working state: `ruff check .`, `mypy .`,
  and relevant tests pass. One commit = one logical change.
- Do not use em-dash (`—`) or en-dash (`–`) in commit messages or code
  comments; use standard hyphens.

---

## 15. Security

- Passwords hashed via Django's default hasher; never store or log plain
  passwords.
- All environment configuration via `django-environ` (see `.env.example`);
  no hardcoded secrets or credentials in code.
- `SECRET_KEY`, database credentials, and (once defined) email credentials
  must never appear in logs, commit history, or error messages.
- Permission checks happen in the service layer, not only via hiding UI
  elements in templates - a vendor without a permission must be denied at
  the service call, not just at the "there's no button for it" level.
- No sensitive information (passwords, tokens, full client contact info)
  in application logs. Audit logs (Section 17) are the correct place for
  "who changed what," not general application logs.

---

## 16. Database

- PostgreSQL, single schema, single tenant (per current scope).
- Migrations: one per logical change, committed alongside the code that
  needs them; never hand-edit an applied migration.
- Constraints do real work: non-nullable FKs where the domain requires
  them (`Client.price_list`), `unique_together`/`UniqueConstraint` where
  duplicates would be a data-integrity bug (`PriceListItem(price_list,
  product)`, `ReceiptSequence(year)`).
- Transactions wrap any multi-model write that must succeed or fail
  together: sale + sale items + receipt + receipt sequence increment is
  the canonical example (ADR 0003) and must use `transaction.atomic()`.
- Soft deactivation, not deletion, for `Client`, `Product`, and `User`
  (`is_active`-style flag) - historical `Sale` data must never reference a
  deleted row.

---

## 17. Dependencies

No new dependency is added without stating, in the PR/commit description:

1. The concrete problem it solves (not "might be useful").
2. What was considered instead (including "write it ourselves").
3. Its ongoing maintenance cost (is it actively maintained? how large is it?).

Current baseline (`pyproject.toml`) is intentionally minimal: Django,
`django-environ`, `django-htmx`, `psycopg`, `gunicorn`, `uuid-utils`,
`whitenoise`, `pillow` (optional Product photos via `ImageField`),
`phonenumbers` (Colombian phone validation, BR-017),
`python-dateutil`, and `openpyxl`, plus dev/test tooling. DRF, JWT
libraries, `structlog`, and any frontend JS framework are explicitly out
unless a future ADR introduces them.

**`openpyxl` (added by ADR 0011).** Used **only** to write the XLSX
sales export; CSV export uses the standard library's `csv` module, so
`openpyxl` never becomes a generic formatter in this codebase.

1. *Concrete problem it solves.* The Administrator sales export must produce
   a real `.xlsx` workbook. The standard library cannot write one - a
   spreadsheet is a ZIP of XML parts with relationships and styles - so
   without `openpyxl` the export could only offer CSV.
2. *What was considered instead.* `xlsxwriter` (rejected: write-only, so a
   test cannot open the produced workbook with `load_workbook` to prove the
   output is a real `.xlsx`); building the `.xlsx` by hand (rejected: a ZIP
   of XML parts is not a reasonable amount of hand-rolled serialization for
   one export); `tablib` / `pandas` / `django-import-export` (rejected: a
   generic framework with a far larger dependency surface than one
   two-format export needs); adding a dependency for CSV (rejected: `csv` +
   `io.StringIO` is the whole implementation).
3. *Ongoing maintenance cost.* Actively maintained, released frequently, of
   medium size, with a stable public API for writing workbooks; it depends
   only on `et-xmlfile`, and it is pinned transitively by the `openpyxl`
   floor in `pyproject.toml`.

**`types-openpyxl` (dev group).** Stubs only, matching the `openpyxl`
floor, and nothing more.
1. *Concrete problem it solves.* `mypy` is strict here and `openpyxl` ships no
   type information, so `apps/sales/exporting.py` failed on four
   `import-untyped` errors. The alternative was a `[[tool.mypy.overrides]]`
   block turning `openpyxl` into an untyped blind spot - which would have made
   the one module doing byte-level output the module with no type checking at
   all.
2. *What was considered instead.* A blanket `ignore_missing_imports` override
   for `openpyxl.*` (rejected: it is a suppression, and Section 13 asks for a
   justification comment on every one; it would also hide real mistakes in
   `Worksheet`/`Cell` usage). Hand-writing a `protocol` for the four openpyxl
   symbols actually called (rejected: a second description of someone else's
   API to maintain, for zero gain over the canonical stubs).
3. *Ongoing maintenance cost.* Zero runtime cost - it is a stubs-only
   distribution with no code, installed under the `dev` group and never in the
   `runtime` image. Track cost sits with whoever tracks `openpyxl`.

**`Chart.js` 4.6.1 (vendored by ADR 0020, approved 2026-11-18; ticket 02
shipped 2026-11-18).** Not a Python dependency: the browser bundle is
committed under `static/vendor/chart.js/4.6.1/` with its MIT license, SHA-256
and provenance note. It never enters `pyproject.toml` and requires no Node
toolchain.

1. *Concrete problem it solves.* The Administrator dashboard trend must offer
   hover/tap tooltips, exact values, scales, responsive behavior and a reusable
   base for future charts without hand-writing those behaviors once per
   visualization, which is the maintenance cost the approved direction exists
   to remove.
2. *What was considered instead.* Evolving the hand-drawn SVG with Alpine
   (rejected as the primary direction: every new chart would reimplement the
   interaction layer); uPlot (rejected: no tooltips or axis-label collision
   handling, and its large-series advantage is irrelevant for 31 daily points);
   ECharts/ApexCharts (rejected: about 60 MB/30 MB unpacked and, for
   ApexCharts, a license needing legal review); a server-rendered image
   (rejected: no interaction); loading it globally from a CDN (rejected: every
   Vendor phone would pay for a screen it cannot see).
3. *Ongoing maintenance cost.* MIT, actively released (4.6.1, October 2026),
   one bundled runtime dependency (`@kurkle/color`), 210,082 bytes raw /
   71,316 bytes with WhiteNoise's gzip / 61,412 bytes with quality-11 Brotli.
   It is loaded only by the dashboard trend, not by the shell; the upgrade
   procedure belongs in `static/vendor/chart.js/4.6.1/README.md`, and
   `Chart.getChart` is the only API the cleanup helper relies on.

**`Brotli` (evaluated for static compression, not adopted).** The WhiteNoise
`CompressedManifestStaticFilesStorage` backend writes Brotli variants only when
the Python `Brotli` package is installed (`whitenoise[brotli]`). It is not a
runtime dependency of the application and is not in `pyproject.toml`; enabling
it later is an installation change with no code change. It belongs to the
separate static-compression task, not to the chart capability.

---

## 18. Frontend

- **Django template syntax rules:**
  - **Single-line comments:** use `{# comment #}` on a single line only.
  - **Multiline comments:** MUST use `{% comment %} ... {% endcomment %}` tags.
  Never put line breaks inside `{# ... #}` blocks, as Django will fail to recognize
  the closing tag and break HTML rendering.
- **Django Templates** for structure, **HTMX** for interactivity (partial
  page updates without a JS framework), **Alpine.js** for small client-side
  behavior (toggles, simple validation feedback), **Tailwind CSS** for
  styling, **Flowbite** for visual base / markup reference (sidebar
  pattern, components). Flowbite JavaScript is never used; Alpine.js
  handles all shell interactivity. Defined in ADR 0006.
- **Application Shell** (`templates/base.html`): persistent sidebar +
  header + `<main id="main-content">`. All authenticated pages extend
  this shell. HTMX navigates within the shell via `hx-boost="true"` on
  `<body>` with `hx-select="#main-content"`. The sidebar is rendered via
  `{% include %}` and receives `tuple[SidebarGroup, ...]` from
  `sidebar_groups_for()` (the flat `nav_items_for()` feeds the dashboard
  card grids, not the sidebar). Login and password reset are standalone (outside the
  shell).
- **Boosted navigation scrolls clear the sticky header (UIX-031):**
  HTMX scrolls the boosted swap target (`#main-content`) to the top of
  the viewport. The header is `sticky top-0` and 4rem tall, so
  `#main-content` carries `scroll-mt-16` to stop below it. Keep the two
  4rem values in sync; without the margin the first card's top padding
  and its heading are clipped underneath the header.
- **An intra-page fragment trigger opts out of the shell's page select (BUG-057):**
  `hx-select="#main-content"` on `<body>` is inherited by every explicit
  `hx-get`/`hx-post` trigger, not only by boosted navigation. A response that
  is a bare fragment has no `#main-content`, so htmx filters it to nothing and
  blanks the target. Such a trigger declares `hx-select="unset"` (or selects
  its own fragment region explicitly), and any new fragment interaction must
  do the same. Boosted links and whole-page forms keep inheriting the shell's
  select.
- **Local Sale Cart recovery copy (ADR 0017).** The Sale Cart remains
  server-authoritative in the Django session. A device-local mirror in
  `localStorage` may store only the last server-confirmed snapshot:
  `owner_id`, `client_id`, product ids and quantities, the idempotency key,
  accepted/presented prices and timestamps. It never stores names, NIT,
  phone, address, product names, credentials or tokens. `owner_id` only
  partitions storage; it is not identity or authorization, and every
  restore is revalidated by the server. The mirror is written from
  successful server responses only, so an edit whose response was lost is
  not presented as recoverable. Restore is explicit and refused when the
  server cart exists. The Sale Cart has its own 12-hour lifetime,
  independent of the Django session's configured 14-day lifetime; the
  local copy has its own 12-hour TTL. Session expiry, cart expiry and
  local-copy expiry are different events. Both the cart and the copy are
  cleared on logout, confirmation or a new Sale. `localStorage` is readable
  by same-origin JavaScript; treat every value as untrusted. The Sale Cart,
  the Local Cart Recovery Copy, the Sale Confirmation Attempt and
  the confirmed Sale are four different concepts (ADR 0017); do not render
  or name them as interchangeable.
- **The Vendor Home states an in-progress cart before offering a new one
  (UIX-041).** When `/panel/` finds a server Sale Cart with a selected Client,
  it renders the contextual «Venta en curso» card between the greeting and
  Nueva venta. The card is a read of the existing cart, not a second authority:
  its amount is the approximate sum of the accepted-price reference already in
  the session, never a price resolution or a Product query, and its two actions
  are a `Continuar` link to `sales:create` and a gated `Descartar` trigger for
  the shared confirmation dialog. Descartar posts to `sales:discard_cart`: it
  clears only the caller's server cart (same expiry/ownership rule as every
  cart touch), marks the local recovery copy as spent and returns to Inicio; it
  never edits a registered Sale or the last-confirmed receipt reference. A
  blocking `SaleConfirmationAttempt` still wins and sends the Vendor to
  `sales:resolve_confirmation` instead of discarding the draft. UIX-065 adds
  the protection layer: with assembled lines, the Home card and the sidebar
  entry for Nueva venta open the shared dialog ("Continuar venta actual" goes
  to `sales:create` untouched; "Descartar e iniciar nueva" posts to
  `sales:new_sale`), while zero lines navigate directly. A live draft also
  turns the Nueva venta card's border and icon neutral so Continuar is the only
  primary action, and paints an amber dot next to the sidebar entry. The shell
  flags for the dot and the off-Home guard come from
  `apps.sales.context_processors.sale_cart_indicator`, which reads only the
  session (zero queries) and never resolves the Client; on Inicio the trigger
  reuses the card's preview for the client name and amount. The shell mirrors
  both flags on `#main-content` and its `syncUI` toggles the sidebar dot,
  aria-label and `data-confirm-open` after an in-shell navigation, so the
  indicator does not keep the previous page's state; the sidebar entry itself
  uses a full navigation and always carries the guard contract. In
  `/registrar/`, the same ticket makes "Cambiar" confirm before discarding a
  cart with lines and warn that prices will be resolved again for the new
  Client; an empty cart keeps the direct fragment swap. UIX-066 closes the
  cleanup loop: whenever the server marks the Local Cart Recovery Copy as spent
  (discard, new sale, change client), the no-client step omits the recovery
  panel even before `localStorage` is purged, so a discarded draft can never be
  offered back. The Vendor Home's messages render below the greeting; success
  feedback fades after four seconds and is closable, while errors and warnings
  stay until dismissed. Other screens keep the historical top message block.
  UIX-067 hardens the replacement and shell sync: cart fragments include
  `#sidebar-draft-badge` and `#change-client-control` as `hx-swap-oob` swaps,
  so the amber dot and the Change guard follow the item count without a full
  sidebar render; `sales:discard_cart`, `sales:new_sale` and
  `sales:change_client` are POST-only and require the dialog's hidden
  `confirm=1` field when the cart has lines (a direct/stale POST gets 400 and
  keeps the cart); and the shell reloads on a persisted `pageshow` or on a
  cached-snapshot `htmx:historyRestore`, so Back cannot show a cached
  Home that predates the draft. A history cache miss is already a fresh server
  response and is not reloaded a second time (UIX-107). The `syncUI` script reads the badge's data
  attributes as the source of truth for the sidebar guard. UIX-068 adds the
  purely visual cleanup: the safe action of the dialog calls `leave(url)`,
  which hides `[data-confirm-modal]` and the mobile drawer synchronously before
  `window.location.href`; the shell also closes both on `pagehide`,
  `htmx:beforeHistorySave`, `pageshow` and `htmx:historyRestore`. It changes no
  endpoint, session, cart rule or badge state.
- **Shell flash messages and discarded-copy suppression (UIX-066).**
  `templates/components/messages.html` owns the shell's flash block. Without
  parameters it preserves the historical static markup. On the Vendor Home,
  `DashboardView` sets `messages_below_greeting`, base suppresses its top block,
  and `workspace.html` includes the component after the greeting with
  `auto_dismiss_ms=4000`: every message gets a close button, success and
  information messages fade and pause on hover/focus, and errors/warnings stay.
  The receipt is the
  other screen that opts into the same block (UIX-069), the Administrator
  sale detail is the third (UIX-072): its post-modification success banner is
  transient in exactly the same way, and the Vendor sale detail is the fourth
  (UIX-120): its cancellation acknowledgement now renders the same transient
  banner as the Administrator surface, with the close control, the four-second
  fade for success/information and the same centered icon/text row. Every
  other screen
  keeps the historical top message block. The messages use
  `role="status"`/`role="alert"`. The no-client step renders the Local Cart
  Recovery panel only when `cart_recovery and not cart_recovery_clear`; the
  clear flag still ships so the shell purges `localStorage`, but a discarded
  draft is never offered back.
- **The sales module's action links share one interactive palette (UIX-072).**
  The Administrator list's "Ver" and the sale detail's `← Volver a Ventas` use
  `text-blue-600`, darken to `text-blue-800` and underline on hover. The
  Administrator detail sets `messages_auto_dismiss_ms` so a successful
  modification is acknowledged by the shared transient banner rather than the
  historical static block. The Vendor sale detail sets it too (UIX-120), so
  its post-cancellation and post-modification acknowledgements are identical
  on both surfaces.
- **The Administrator prints the receipt from the sale detail (UIX-093).**
  `/ventas/<uuid>/` renders the shared receipt body in a `hidden print:block`
  region and marks the whole administrative layout `print:hidden`, so paper
  carries the Receipt alone (including the modification trail of a modified
  Sale). "Imprimir comprobante" is a `type="button"` calling `window.print()`
  in place; the Receipt number in "Información de la venta" is plain data, not
  a link. `sales:admin_sale_receipt` stays registered for direct/legacy access
  but is no longer offered from the detail. The Vendor flow is deliberately
  excluded and must stay so: `/mis-ventas/<uuid>/` keeps "Ver comprobante" →
  `sales:receipt`, the in-shell mobile receipt that serves as the field's
  digital slip and sharing base.
- **Every module's "← Volver a ..." link is one shared component (UIX-089).**
  Form/detail screens and the inventory ledger pages include
  `templates/components/back_link.html` with a resolved `href` and a Spanish
  `label`; the partial owns the arrow and the Conteo reference palette
  (`inline-flex items-center gap-1 text-sm font-medium text-blue-600
  hover:text-blue-800 hover:underline`). A mobile surface may pass
  `extra_classes` for its touch target, but no screen re-declares the palette
  or falls back to gray secondary text. The assertion lives in
  `tests/test_back_link_standard.py`; a new module screen includes the partial
  instead of hand-writing the link.
- **Every list paginates through one shared component (UIX-091).**
  `templates/components/pagination.html` owns the Auditoría footer shape:
  `Mostrando registros X-Y de Z` on the left, and Anterior + the elided page
  numbers + Siguiente in one block on the right. It renders nothing while
  `page_obj.paginator.num_pages <= 1`, so a short list shows no dead controls.
  Every link comes from the view's own state builder, so paging preserves the
  active search, filters, sort and dates and page 1 stays implicit. Table lists
  paginate at 25 (Ventas, Mis ventas, Existencias, Movimientos, Historial de
  producto, Clientes, Usuarios and Auditoría); the Product card grid at 24 on a
  four-column grid from the extra-large breakpoint (three at large, two from the
  small breakpoint), keeping whole rows. Lists with a partial results
  region pass `pagination_target` and get `hx-get`/`hx-target`/`hx-select`/
  `hx-push-url`; the rest ride boosted navigation. The shared contract is
  asserted in `tests/test_pagination_standard.py`; do not hand-write a
  pagination nav again. Price lists are exempt from the page-size rule.
- **Every image picker shares one button and one status text (UIX-099).**
  `core/form_styles.py` owns `FILE_PICKER_BUTTON_CLASS` (the soft-blue
  `file:` button with its hover state) and `FILE_PICKER_STATUS_TEXT_CLASS`
  (`text-sm text-gray-600`, so "Ningún archivo seleccionado" never turns
  blue). The Empresa logo input and the Product photo input compose both; the
  box utilities stay where the visible border lives - on the input itself in
  `/empresa/`, on the selectable card in `/productos/nuevo/`, so the create
  screen keeps its thumbnail, help text and whole-area click. Both boxes carry
  `hover:border-blue-400 transition-colors cursor-pointer`, and neither
  reintroduces the browser's native gray `file:` button. The shared contract
  is asserted in `tests/test_file_picker_standard.py`; do not copy the
  `file:` classes into a new form.
- **The picker is one interactive unit and never paints hidden controls
  (UIX-100).** The shared button adds `file:cursor-pointer`, so the hand
  cursor covers the pill as well as the rest of the box, and
  `group-hover:file:bg-blue-100` lights the pill from anywhere in the
  clickable area. The `group` owner is the selectable card in
  `/productos/nuevo/` and a neutral wrapper around the input in `/empresa/`,
  never a broader container that would light the pill from unrelated text.
  The edit screen, whose input has no clickable card, keeps `hover:file` and
  its structure. Controls that `x-show` keeps hidden on arrival ("Quitar
  imagen" and "Cancelar selección", plus the stored-photo removal label when
  no photo exists) ship `x-cloak` so the first paint already hides them. Do
  not use a static `hidden` class together with `x-show`: Alpine clears the
  inline display when the control appears, but the class keeps it hidden.
  This contract is pinned in `tests/test_file_picker_standard.py` and the
  products/company screen suites.
- **The confirmation closes the flow on a full page (UIX-069).** Confirming a
  Sale is a terminal transition, not an in-page fragment: the dialog's native
  form (`status_modal.html`, driven by the trigger in `cart_bar.html`) and the
  price-difference acceptance in `price_difference.html` declare
  `hx-boost="false"`, and an htmx caller that still reaches `sales:confirm` is
  answered with `HX-Redirect` instead of a followable 302. The browser therefore
  loads the receipt as a whole document,
  which is what rebuilds the sidebar from the session after `_finish_sale`
  cleared the Sale Cart: `#sidebar-draft-badge` is inactive and the Nueva venta
  entry carries no `data-confirm-open`, so no modal offers a draft that no
  longer exists. The receipt owns the confirmation feedback:
  `VendorConfirmSaleView` queues `SALE_REGISTERED_MESSAGE`,
  `VendorSaleCreatedView` sets `messages_auto_dismiss_ms=4000`, and base
  renders that block (marked `no-print`) so the flash is consumed on the
  receipt and cannot reappear on a later screen. The receipt's exits are
  independent navigations too: Nueva venta posts to `sales:new_sale` with
  `hx-boost="false"`, while Imprimir stays a `window.print()` browser call.
  Do not simplify the confirmation form back to a boosted one: the sidebar is
  rendered once per full page, and a partial `#main-content` swap cannot
  correct it.
- **The cancellation form is a full-page native form (ADR 0021).**
  The cancellation screen is shared by `sales:cancel` (Vendor surface) and
  `sales:admin_cancel` (`/ventas/<uuid>/cancelar/`); the route the actor came
  from, not their role, decides the active shell entry and whether the way
  back is the administrative detail or the Vendor detail.
  `templates/sales/cancel.html` declares `hx-boost="false"` so the shell's
  boost does not intercept its POST. An invalid reason answers `400` and stock
  contention answers `409`; both render the full cancellation page with their
  messages visible, and neither changes the Sale, the ledger or the audit
  trail. The `400` keeps its error on the rejected field; the `409` uses
  `form.non_field_errors`. The dialog and the screen state that the whole
  Sale is cancelled (not one Product), that controlled units return to stock
  and that a later quality problem is registered as a loss. Do not turn it
  into an htmx fragment form without
  applying the `200` feedback contract, and do not add a global
  `responseHandling` override: htmx does not swap `4xx` responses by default,
  which is exactly why the form is native.
- **The sale confirms through the shared dialog and replaces its history entry
  (UIX-071).** The green `Confirmar venta` control is a `data-confirm-open`
  trigger, not a submit: it opens `templates/components/status_modal.html` with
  `data-confirm-title`, `data-confirm-entity` (the Client), the new optional
  `data-confirm-summary` (item count and total) and `data-confirm-note`, the
  labels `Confirmar y emitir` / `Seguir editando`, and
  `data-confirm-guard-submit`. Do not add a second modal for this; the shared
  dialog only gained optional copy slots (`summary`, `note`) and a
  presence-only `data-confirm-terminal` marker. The trigger starts disabled
  through its own `blocked` state when there are no lines, an unavailable
  line, an inactive Client or a pending price difference. The dialog's native
  form carries the terminal marker; `cart_scripts.html` intercepts its submit,
  sends the POST with `HX-Request: true` and navigates with
  `window.location.replace` to the `HX-Redirect` destination, so the receipt
  takes the place of `/registrar/` in the browser history and Back cannot
  return to the closed cart. The acceptance form carries the same marker. The
  header response never renders the destination, which keeps the flash message
  queued for the final GET. This is progressive enhancement: without
  JavaScript the native POST runs and every server rule still holds, with
  idempotency as the duplicate guarantee. Consequently every redirect in
  `VendorConfirmSaleView.post` goes through `_full_page_redirect`, including
  rejections and the foreign-cart answer; do not reintroduce a plain
  `redirect(...)` there.
- **Confirming is final (UIX-070).** A confirmed Sale requires no
  acknowledgment: `blocking_confirmation_attempt` returns only a `pending`
  attempt, so Inicio, Nueva venta, Mis ventas and the sidebar open immediately
  after the receipt. `VendorStartNewSaleView` only retires the recovery
  reference, clears the cart and marks the local copy as spent; it never
  acknowledges or inspects a confirmed attempt. The `SaleConfirmationAttempt`
  has no `presented_at`/`acknowledged_at` state (ADR 0018); retention is 90
  days from `resolved_at`. The receipt offers exactly two actions, Nueva venta
  (primary blue) and Imprimir (outline); Mis ventas lives only in the sidebar,
  so do not add a third receipt action back.
- **Sidebar responsive behavior:** Desktop (>= 1024px): inline, 250px
  expanded / 72px collapsed, toggle at bottom, state in `localStorage`.
  Mobile/tablet (< 1024px): drawer overlay, 280px, state in Alpine.js
  (`mobileDrawerOpen`), independent from desktop state. Drawer closes
  immediately on item selection. Active item: left border accent +
  text/icon in accent color.
- **Sidebar state is restored before the first paint (BUG-058):**
  `localStorage` is not readable by Django, so a synchronous `<head>` script
  copies the stored collapse preference onto
  `<html data-sidebar-collapsed="true|false">` before the body is parsed;
  `data-sidebar-drawer="open|closed"` mirrors the mobile drawer. The shell's
  `<style>` block drives the 250px/72px desktop width, the `.shell-content`
  offset, the drawer's 280px width and the visibility of
  `[data-sidebar-label]` / `[data-sidebar-center]` from those two
  attributes. Alpine only flips the attributes and persists the preference;
  it never owns the layout. Never move those widths, offsets or label
  visibility back to `:class`/`x-show`: Alpine boots after the first paint,
  so that reintroduces the expanded-then-collapse flash on every reload.
  Keep the 1024px breakpoint and the 250/72/280px values in the shell CSS in
  sync with Tailwind's `lg` breakpoint.
- **Sidebar navigation:** Admin sidebar has categorized groups
  (GENERAL, VENTAS, CATÁLOGO, CLIENTES, ADMINISTRACIÓN) as static
  labels. Vendor sidebar is flat. Categories only render when they have
  visible items. Items are driven by effective catalog permissions; the
  sidebar is never a security boundary.
- **Header:** Desktop: section title (`#page-title`) + user name.
  Mobile: hamburger + section title, no user name. Title syncs via
  `data-page-title` on `<main>` + Alpine.js after HTMX swap.
- **HTMX loading:** single load in `base.html`. Per-page CDN loads are
  removed. Loading indicator during navigation (Alpine reacts to HTMX
  lifecycle events).
- **Heroicons:** SVG inline in templates. `NavItem.icon` is static
  metadata, not a user preference.
- **Shared confirmation component** (`templates/components/status_modal.html`,
  ADR 0009): one dialog for every confirmation in the system, generalized out
  of the Clients-only modal of ADR 0007. The component is
  **operation-agnostic** - it owns the dialog, the two submit paths and the
  hidden-field plumbing, never the operation. A trigger element carries the
  whole contract in `data-*` attributes: `data-confirm-open` marks it, then
  `title`, `entity` (shown emphasized), `body` (the consequence sentence,
  which must not repeat the entity name), `label`, `cancel` (default
  "Cancelar"), `cancel-url` (optional: the safe action navigates there instead
  of only closing), `cancel-tone` (`primary` paints the safe action blue;
  default neutral), `url`, `method` (default `POST`), `mode` (`htmx` | `form`),
  `target` (selector swapped in htmx mode), `tone` (`danger` | `primary`,
  default not destructive), `icon` (optional, `danger` | `info`, default none)
  and `initial-focus` (`confirm` | `cancel`, default `confirm`). Any number of
  `data-confirm-field-<name>` attributes become hidden POST fields named
  `<name>`. Two submit modes live in that one dialog: `hx-post` +
  `hx-swap="outerHTML"` for fragment swaps (closing on a 200), and a native
  `method`/`action` form with `hx-boost="false"` for operations that end in a
  PRG redirect. A trigger that is a real link must declare `hx-boost="false"`
  so the shell's boosted navigation cannot race the dialog, and the dialog's
  document click handler cancels the trigger's default navigation before
  opening. One text set per trigger, not two variants switched by state -
  a state change re-renders the fragment carrying the trigger. Copy is inserted
  with `x-text`, never `x-html`; `hx-confirm` and `window.confirm` are banned
  everywhere. Do not add a second modal, and do not reintroduce include-time
  parameters. `icon` and `cancel-tone` are matched against fixed allowlists
  before rendering, so a trigger can never inject markup or classes through
  them.
- **The confirmation dialog is rendered once, by the Application Shell.**
  `templates/base.html` includes it **outside** `#main-content`, because the
  shell's boosted `hx-select="#main-content"` navigation filters that element
  out of every response and would otherwise destroy a dialog mid-interaction.
  A screen must therefore **not** include the component itself, and must not
  pass a `show_status_modal`-style flag: the dialog is always present, and what
  a permission gates is the **trigger**, not the dialog. Consequently, tests
  assert trigger presence per screen - use
  `tests.markup.confirm_trigger_count(markup)` (and `page_body(markup)` for
  other screen-scoped assertions), never a bare `"data-confirm-open" in html`,
  because the sidebar's sign-out trigger and the dialog's own script both make
  that substring meaningless.
- **A screen that needs its own dialog renders it inside its `#main-content`.**
  The confirmation dialog is included by the shell because nearly every screen
  wants it; nothing else may be, or every Vendor page would carry markup it can
  never open. A screen-specific dialog must travel with the content that
  `hx-select="#main-content"` replaces, so Alpine initializes it after boosted
  navigation. This is *not* a second convention for the confirmation dialog -
  the include for `status_modal.html` stays in `base.html` and that dialog stays
  unconditional.
- **The sales export dialog is a separate component, not a second mode of the
  confirmation dialog** (ADR 0009 vs ADR 0011). `status_modal.html` confirms an
  *operation* and takes no input; forcing a five-field form through it would
  make each of the eleven existing triggers declare parameters that do not apply
  to them. Its contract is its own `data-*` namespace - `data-export-open`,
  `data-export-title`, `data-export-default-format` - sharing no name with
  `data-confirm-*`, so a trigger cannot open the wrong dialog. Two consequences
  differ from the confirmation dialog and are deliberate:
  - **Both the trigger and the dialog are permission-gated.** One screen needs
    this dialog, and rendering it for users who can never open it is dead
    markup; the endpoint still enforces `sales.export`, so this is about not
    offering an action that cannot succeed.
  - **Its form posts to `{% url 'sales:export' %}` directly** and carries the
    endpoint as markup, not as a trigger attribute: a URL on the trigger would be
    a second source of truth that could point the dialog at the list.
  It renders inside the sales page, keeps `x-trap.inert.noscroll.noautofocus`,
  has no `hx-confirm`/`window.confirm`, and is asserted with
  `tests.markup.export_trigger_count` - the same trap as
  `data-confirm-open`, because its own script queries `[data-export-open]`.
  Its date inputs render `|date:"Y-m-d"` explicitly: the widget's own
  formatting localizes to the active locale, and `<input type="date">` only
  accepts ISO.
- **The date bounds are a UX layer, never the rule - and both sales surfaces
  carry the same pair.** The export dialog writes its own inputs: both get
  `max` = today (a sale cannot exist in the future), and the end field gets
  `:min` bound to the start field so its mini-calendar stops offering days
  before the range begins. `:min` is an Alpine binding rather than a static
  `min` precisely because the start is editable - a rendered-once `min` would
  move only on reload, which is exactly the "filled in, and apparently valid,
  but impossible" state this avoids. The list's filter gets that identical pair
  from `SalesFilterForm.__init__` (widget `max` plus the same `:min="dateFrom"`
  binding, resolved against the form's own Alpine scope), because the widget is
  the only date input that screen renders: one definition of the picker rules,
  so the screen and the file cannot end up with different ceilings. `today`
  comes from `timezone.localdate()`, never `date.today()` - the business runs on
  `America/Bogota` and the server host need not - read from the view by the
  dialog and from the form by the widget.
  **The authority is the shared `core.date_range` rule**, applied by
  `SalesFilterForm.clean` for both sales forms (and by the audit and inventory
  forms): no date after today, and no range that runs backwards, each complaint
  attached to the field the user has to fix. `SalesExportForm` inherits those
  and adds exactly one deviation of its own (both bounds required); `min`/`max`
  only stop the impossible day from being picked, so a crafted POST still meets
  the form's own rules and must not be assumed to have been caught here. The
  list gates its
  `Filtrar` button on the same `rangeInverted`, states the same sentence
  verbatim, and renders the server's complaints inline - hiding the live one
  while an inline one is showing, so a single mistake never reads as two. For
  the same reason the invalid state is *marked* as well as announced: raising
  the start above a chosen end leaves that end in the field (deleting what
  someone typed is worse than refusing it) and, in the dialog, binds
  `:aria-invalid` to `rangeInverted` on **both** fields with an `aria-invalid:`
  border, so a filled value never reads as a usable one.
- **Focus management in the dialog** is deliberate and load-bearing. The
  dialog carries `x-trap.inert.noscroll` so Tab stays inside it, the rest of
  the page is hidden from assistive technology, and the background stops
  scrolling; the backdrop is `backdrop-blur-sm`. It also carries
  **`.noautofocus`**, without which the plugin's own `initialFocus` would pick
  the first `[autofocus]` in DOM order - the hidden button of the *other*
  submit mode - and focus would land on an invisible control. The component
  therefore focuses the button itself, chosen from `initial-focus` **and** the
  active `mode`.
- **Returning focus to the trigger is the mechanism's job, not the
  component's.** The Focus plugin records `document.activeElement` when the
  trap activates and restores it when it deactivates, so closing the dialog
  hands focus back to the trigger with nothing written in the template. Do not
  "fix" a focus problem by adding manual focus handling to the component -
  that fights the plugin and is how the trap gets duplicated onto the wrong
  element. The trap belongs on the `role="dialog"` panel, never on the
  overlay root or the backdrop, and exactly one element may declare it: the
  plugin activates at that element, and a second trap would restore focus to
  whatever was focused at *its* activation instead. The markup contract is
  pinned in `apps/accounts/tests/test_confirm_modal.py`
  (`TestDialogAccessibility`), which asserts the attribute on the panel, the
  absence of a second declaration, and `.noautofocus` - deliberately markup
  only, since ADR 0009 claims no browser-tested JS behavior.
- **Alpine's Focus plugin is a separate partial that must precede the core.**
  `templates/components/alpine_focus.html` is included *before*
  `templates/components/alpine.html` (see below); the standalone login page
  includes the core only, because it has no dialog to trap.
- **Double-submit guard is opt-in** (`data-confirm-guard-submit`, read with
  `hasAttribute`, so it is never a `dataset.*` lookup). When present, the
  confirm button disables itself on the form's `submit` event - not on a
  button `click`, which would miss a repeated `Enter` in a text field. Only
  sign-out opts in today: the 11 state-change triggers keep their current
  behavior untouched, and a session-ending POST must be sent once.
- **Alpine is loaded through partials, not per page.**
  `templates/components/alpine_focus.html` (the `@alpinejs/focus` plugin) is
  included *before* `templates/components/alpine.html` (the core), because the
  core auto-starts on a microtask and dispatches `alpine:init`; anything
  registering an Alpine plugin must already be on the page by then. The shell
  passes `focus=True` explicitly rather than relying on the include's inherited
  context - an omitted value silently means "no plugin" and would break
  `x-trap` with nothing to show for it. The standalone login page passes
  `focus=False`. Both scripts are CDN pins, deferred, loaded once in
  `base.html`.
- **Tailwind toolchain (compiled, no CDN):** Tailwind is compiled ahead of
  time with the pinned **standalone CLI 3.4.17** (`tailwind.config.js`,
  `tailwind/input.css`) and served as one static asset
  (`{% static 'css/tailwind.css' %}`) on every screen, standalone pages
  included. Production compiles it in the Dockerfile's `tailwind` stage before
  `collectstatic`, so WhiteNoise fingerprints, compresses and serves it with
  the rest of the manifest. Development rebuilds the local
  `static/css/tailwind.css` with `scripts/build-tailwind.sh` (or `.ps1`) after
  a class change; the dev compose bind mount otherwise serves that file. The
  content globs cover templates, static scripts and the Python modules that
  hold literal class strings (`apps/**/*.py`, `core/**/*.py`,
  `config/**/*.py`), so a class built from a non-literal expression would be
  missed - keep such class names literal. No Node.js toolchain is needed and no
  screen loads `cdn.tailwindcss.com`. HTMX and Alpine remain the existing CDN
  pins; they are not vendored by this toolchain.
- **Administrator dashboard chart (ADR 0020, approved 2026-11-18; tickets
  02-05 shipped and browser-accepted 2026-11-18).** Chart.js 4.6.1 is
  vendored under `static/vendor/chart.js/4.6.1/` and used **only** by the
  daily trend; the rankings stay tables. `static/js/charts.js` is a small
  chart-agnostic helper loaded synchronously from `base.html` so an inline
  content bootstrap can find it; it is not the library. Chart.js itself is
  fetched only by `SnacksalesCharts.load()` when the trend bootstrap calls it,
  never in `base.html` and never on a Vendor screen. Each chart owns its
  instance (no global chart variable); `Chart.getChart(canvas)` prevents
  duplicates and `htmx:beforeCleanupElement` destroys the instances inside the
  swapped target. Alpine initializes swapped content but has no public `x-data`
  teardown, so it is not the lifecycle owner. Clicking or tapping anywhere in
  a day's column (the whole column is the hit area: `mode: "index"`,
  `intersect: false`, `axis: "x"`) fixes and highlights the selection, and the
  plot answers the pointer with a hand cursor and a lighter hovered bar
  (UIX-105); the panel below the chart is an `aria-live="polite"` region that
  states the date, amount and count, so the selection is never carried by
  colour alone. Permanent labels mark the maximum, last and selected day and
  yield by that priority when they collide at any width; the maximum/last
  summary is `sr-only` text (UIX-105 removed the duplicate visible line under
  the axis), so a skipped label still leaves its value to assistive technology
  and to the table. The tooltip is an external HTML box
  clamped inside the chart region (never a canvas drawing that could be cut at
  the first or last bar), and the arrival animation is disabled under
  `prefers-reduced-motion`. Money and dates are formatted by
  the server; the payload carries no URL and the readout copies the `href` from
  the Django-rendered table row - and hides its link when that row has none.
  The table is an independent accessible representation (row clicks do not
  update the readout and rows carry no selected state); the canvas is
  `role="img"` and not a tab stop. The chart region ships `hidden`; since
  BUG-110/UIX-116 an empty placeholder reserves its height and the readout is
  already in the flow, so mounting the chart does not grow the card. The
  bootstrap reveals the region only with a runtime and hides the placeholder,
  region and readout on failure, a `<noscript>` message points at the "Ver los
  valores por día" disclosure, the shell's `html:not(.js)` rule hides the
  placeholder/readout (BUG-111/UIX-117; never a `<noscript><style>`, which htmx
  turns into a real stylesheet when it parses a swap inside its
  scripting-disabled template), and a failed
  helper or library shows the fallback message. Do
  not render an empty canvas or a dead "select a day" invitation for a page
  without JavaScript. **Back/Forward is a fresh render, not a revived
  snapshot (BUG-107/UIX-107, BUG-109/UIX-109):** the dashboard root declares
  `hx-history="false"` so htmx never restores a cached dashboard whose canvas
  no script re-created, and `#main-content` carries `hx-history-elt` so only
  the page region is cached/restored while the persistent shell and its
  one-time scripts are untouched. The dashboard also purges its own legacy
  history entries on render, because htmx does not delete an entry saved
  before the marker existed; that entry would still restore stale markup under
  the previous page's shell and trigger the repair reload. On a history cache
  miss the shell adopts the response main's `data-page-title`/
  `data-active-nav`/cart flags (htmx copies only its children) and runs
  `syncUI()`; a cache miss already carries a fresh server response and is not
  reloaded again, while a real snapshot restore and a bfcache `pageshow` stay
  revalidated by the shell's reload. **A period change swaps only the data
  (BUG-112/UIX-118):** the period chips request `accounts:dashboard_periods`
  with `hx-select="unset"`, `hx-swap="none"`, `hx-push-url` and
  `hx-boost="false"`. The fragment returns OOB blocks for
  `#dashboard-period-summary`, `#dashboard-period-rankings` and
  `#trend-data`; the chart card and canvas stay static, so the bootstrap
  reuses the same canvas and controller and calls `chart.update('none')` in
  the swap task (a new window reuses bar elements by index, so an animated
  update would slide bars between columns). When the previous page has no
  chart (`chart=0`), the fragment replaces `#dashboard-trend-slot` with the
  whole card instead; Hoy removes it. The old `hx-preserve` move is gone.
  The dashboard root declares `overflow-anchor: none` (BUG-113/UIX-119):
  the summary/ranking heights follow the data and browser scroll anchoring
  would otherwise land the page scrolled down after the first real period
  click following an arrival. `href` remains the full page for no-JavaScript.
  The dashboard card border
  is `border-gray-300` (UIX-110) for a clear edge on the `bg-gray-100` shell.
  The exact screen contract lives in `docs/ui-specs/dashboard-admin.md`.
- **Mobile-first for Vendor-facing screens** (sale registration, workspace/
  Inicio, cartera de clientes, product catalog): large touch targets, minimal
  steps, usable one-handed where reasonable (`docs/PRD.md` Section 12; Vendor
  Home specification: `docs/ui-specs/vendor-home.md`). All custom screens share
  the Application Shell; the sidebar complements the landing pages, it does not
  replace them.
- **The mobile sale workspace is catalog-first (UIX-039).** `/registrar/` is
  not a single continuous column of catalog plus order. The catalog owns the
  scroll; the order lives in a bottom sheet opened from the persistent bar.
  The bar carries the item count, the running total and the confirm action; the
  sheet shell (`templates/sales/partials/cart.html`) sits outside the `#cart`
  swap target, so an edit inside an open sheet never closes it. Each cart
  mutation swaps only `cart_body.html` and sends the affected catalog row and
  the bar back as `hx-swap-oob` swaps. A carted catalog row renders the compact
  `-`/quantity/`+` stepper instead of `+ Agregar`; its `+` stops at the known
  balance (or 999 when stock is unknown). The cart line is two compact levels
  (name plus subtotal, then quantity controls plus a trash control) and never
  prints the internal stock arithmetic. UIX-064 later added the transient
  "Máximo disponible: N" note and the unified stock clamp; the confirmation
  remains the authority. Any new sale-flow fragment must keep the bar and
  catalog row in sync rather than relying on a page reload.
- **Quantity fields are live and integer-only (UIX-063).** Both the cart line
  and the carted catalog row use a `type="text"` field with
  `inputmode="numeric"`, `pattern="[0-9]*"` and `maxlength="3"`; keydown
  rejects `.` `,` `+` `-` and letters, paste is sanitized, and a 350 ms
  debounce posts the absolute quantity while the Vendor types. The live form
  uses `hx-swap="none"`: the server answers with OOB swaps only, never a
  replacement of the focused input. A cart-sheet edit OOBs the line
  subtotal/limit note, the notices, the catalog row and both summaries; a
  catalog edit OOBs the hidden `#cart` body and the summaries and leaves its
  own row alone. Only an invalid or unavailable submission falls back to a full
  cart-body swap. Keep the OOB catalog row's card classes identical to the
  initial row (`bg-white rounded-xl border border-gray-200 shadow-sm p-3.5`),
  the decrement control visibly bordered, and "Ver pedido" a blue
  medium-weight action with an up chevron. The focus-preserving split is
  load-bearing; do not "simplify" it back to a full cart swap on every input.
- **The quantity ceiling is one real stock value (BUG-064 / UIX-064).** Both
  the cart line and the catalog row derive their `maxQuantity` from the
  product's real balance (or 999 when uncontrolled), never from the previous
  DOM value or the existing over-stock line. An input above the ceiling clamps
  in the act; `+` is disabled at the ceiling; an inherited over-stock value
  still renders that real ceiling so the next edit corrects it. An empty field
  is a legitimate focused state: `onInput` must not restore the previous digit
  or submit anything; `blur` normalizes empty/zero to 1 and syncs. The limit
  note carries the real label from `VendorAvailability.line_limit_label`
  ("Máximo disponible: N", "Agotado" at zero) and is hidden immediately when
  the value returns to the valid range, including through the live OOB note.
  The confirmation remains the authority if stock moved after the read.
- The `Receipt` template needs a `@media print` stylesheet in addition to
  its normal responsive layout, since it must render usably both on screen
  and via browser print (`docs/spec-mvp.md` user story 52).
- **Site icon and standalone error pages (ADR 0022).** The site-icon `<link>`
  tags are rendered from the same `company` context as the rest of the
  identity; the shell, login and reset pages use the versioned URLs when the
  complete set exists and the stable route otherwise (monogram before the
  backfill), while the error pages always use the stable public route. The
  stable route serves the current stored Site icon, the monogram or the static
  fallback and `/favicon.ico` resolves the same representation for the ICO
  with no redirect; neither route ever serves the master. The error templates are standalone
  documents: no `base.html`, no Tailwind/Flowbite/Alpine/HTMX/CDN, inline CSS,
  one `h1`, one "Ir al inicio" link to `/`, `lang="es"` and `noindex`. They
  render with a plain context (no `request`) so the company context processor
  and the ORM never run; a 500 has a minimal inline fallback. Ticket 06
  (2026-11-25) shipped the 400/403/404 half: the static identity lives in
  `apps/company/static_identity.py`, the copy table and handlers in
  `config/error_pages.py`, the shared document in
  `templates/errors/error_page.html`, and the handlers in `config/urls.py`.
  Ticket 07 (2026-11-25) shipped the 500 half: `server_error` renders the same
  document for both Django call shapes, and a literal
  `SERVER_ERROR_FALLBACK_HTML` with no template loader, URL resolver or ORM
  answers when the template or the URLconf fails while Django keeps logging the
  original exception. Ticket 08 (2026-11-25) shipped the CSRF failure view:
  `CSRF_FAILURE_VIEW` renders the same document with the expired-session/form
  copy, no `reason`, no query and a real 403, and marks an htmx rejection with
  `X-CSRF-Failed: 1`. **Ticket 10 (2026-11-25) shipped the minimal HTMX error
  layer** in `templates/components/htmx_error_layer.html`, included once by the
  shell outside `#main-content`: page-level GET errors navigate to the error
  page, fragment 4xx is left to the flow, fragment 5xx and network errors
  (`sendError`/`timeout`) show one non-blocking notice, and a CSRF marker
  reloads. A successful request hides only the network notice. The notice is
  one reused `role="alert"`/`aria-live="assertive"` node with real
  "Recargar"/"Cerrar"
  buttons, and it is moved inside the confirmation dialog panel when that
  dialog is open so `x-trap.inert` does not make it inert (a
  `MutationObserver` returns it to the shell host on close). "Recargar" is an
  explicit `window.location.reload()` behind a one-shot flag and never repeats
  a POST. Do not add a second loading bar; the existing one hides on
  `htmx:afterRequest` for success, HTTP errors, aborts and timeouts.
  `tests/test_htmx_error_layer.py` pins the markup and listener contract and
  the manual browser checklist covers the live behavior.
- **Company identity surfaces (ADR 0019).** The identity page is
  `company:identity` (`/empresa/`), a full in-shell page, not a modal; the
  sidebar entry is "Empresa" in ADMINISTRACIÓN, gated by
  `company.manage_logo`, and the logo keeps its Inicio link with no pencil
  overlay. Ticket 02 (2026-11-16) ships the sidebar/drawer 40 px logo with the
  initial fallback and the 56 px login/reset block. **Ticket 03 (2026-11-16)
  ships the page and its raster editor:** the read-only commercial name, the
  no-logo initial state or the current logo with its version, the file input
  accepting PNG/JPEG/WebP, and a master-backed editor. The sidebar entry sets
  `hx-boost="false"`: the local Cropper bundle lives in the page head, so the
  page always loads as a document. The page uses the existing card, button,
  form-validation and message components. Cropper.js 2.3.1 is vendored locally
  under
  `static/vendor/cropperjs/2.3.1/` with its MIT license and SHA-256; it is
  loaded only on that page, never from a CDN, and no Node toolchain is
  introduced. Its exact contract: a fixed square `cropper-selection`
  (`initial-coverage="1"`, `aspect-ratio="1"`, no `movable`/`resizable`/
  `keyboard`); the image is moved/zoomed through `cropper-image.$move`, `$zoom`,
  `$resetTransform` and `$center("contain")`; the keyboard wrapper moves and
  zooms the image, not the selection; the export is
  `selection.$toCanvas({width: 1024, height: 1024})`, never
  `cropper-canvas.$toCanvas`; `theme-color` is the real primary
  `#2563eb` (Tailwind `blue-600`), with no global shadow-DOM selectors. The
  explicit teardown removes the generated canvas, restores the source image,
  removes the keyboard listener and revokes object URLs, then clears the file
  input and editor state; `destroy()` is not the contract. The client-side
  raster-quality guidance is honest about being browser-only: the smaller
  source side below 256 px is rejected before the cropper, and the server
  validates and re-encodes only the received PNG and never claims to verify the
  original resolution. A rejected save keeps the cropper and the chosen file
  because only the feedback fragment is swapped.
  **Ticket 04 (2026-11-16) ships the shape and removal controls:** the
  selector offers Cuadrada/Redondeada/Circular side by side, each with a 64 px
  miniature of the current master in that shape (the explicit three-shape
  preview), plus Alpine live support previews (sidebar, collapsed sidebar,
  receipt); the button is enabled by a shape difference alone or by a valid
  file.
  Without a logo the selector is disabled, a hidden `circle` is submitted and
  the initial circular fallback stays. A shape-only save posts the hidden
  `expected_version`; the service compares it after locking the singleton and
  regenerates display/small from the stored master, so a stale page gets
  "El logo cambió en otra sesión", the current identity and "Recargar
  identidad" instead of re-applying the old shape. A page that omits the field
  is a stale-form validation error, not a false session conflict. An image
  replacement keeps last-saved-wins and applies the selected shape.
  "Quitar logo" sits beside the current logo summary (UIX-103) and opens the
  shared confirmation dialog in native form mode against `company:remove_logo`
  and ends in a full POST/redirect/GET, so the shell and sidebar rebuild
  around the initial; removal never deletes retained versions or files.
  Without JavaScript the file is submitted uncropped,
  so the `<noscript>` note explains that only a square 512-1024 px file can
  satisfy the server instead of the browser's editor and that SVG files need
  JavaScript to become PNG.
  **Ticket 07 (2026-11-16) ships the SVG input:** the picker accepts
  `image/svg+xml` alongside the three raster formats. The browser reads the SVG
  as text (5 MB and 1,000,000 characters), rejects `<!DOCTYPE`/`<!ENTITY`,
  parses with `DOMParser` as `image/svg+xml`, rejects `parsererror` and a
  non-`svg` root, caps at 5,000 nodes and 20,000 px per `<svg>` element
  (nested ones included), and walks every
  element rejecting the fifteen active elements (`script`, `foreignObject`,
  `iframe`, `object`, `embed`, `audio`, `video`, `canvas`, `animate`,
  `animateMotion`, `animateTransform`, `set`, `discard`, `handler`,
  `listener`), every `on*` attribute, external `href`/`xlink:href` (internal
  `#id` refs elsewhere, data PNG/JPEG/WebP only in `<image>`), every
  `<a href>`, and any
  `style`/`<style>`/`fill`/`stroke`/`filter`/`clip-path`/`mask`/`marker-*`/
  `cursor` whose CSSOM analysis finds `@import`, `image(`, `image-set(`, an
  external `url()`, `javascript:` or `expression(`. The 5 MB ceiling arrives
  from the server as `data-max-bytes`, so the browser guard and
  `MAX_COMPANY_LOGO_BYTES` cannot drift. A browser without
  `CSSStyleSheet`/`CSSRule` gets a specific Spanish message instead of a false
  "unsafe structure". The validated DOM is
  serialized with `XMLSerializer` and that blob is loaded as an `<img>`; the
  original bytes are never inserted inline or parsed as HTML. Since UIX-101 it
  is drawn into a transparent canvas whose shorter side reaches 1024 px and
  whose longer side grows proportionally (capped at 8192 px), then exported to
  PNG, so a 400 x 300 SVG becomes 1365 x 1024 instead of a stretched square,
  and the cropper and the form only ever handle that PNG and the server only
  ever receives it. A tainted canvas, a failed image load or an empty export
  shows a Spanish error, clears the file and enables nothing. Quality says
  exactly "SVG
  rasterizado a 1024 px." without comparing intrinsic dimensions to a photo or
  promising print sharpness, and adds the embedded bitmap warning when an
  `<image>` carries a data raster. The docs state that this inspection is a
  browser defense, not a server security guarantee; UIX-095 removed that
  technical disclosure from the page's help copy.
  **UIX-095 (2026-11-16) simplifies the page's user-facing copy:** the commercial
  name is static read-only data in a `dl` block (no `<input>`, field border,
  text cursor or interactive focus); the file help says "Formatos
  permitidos: PNG, JPEG, WebP o SVG (mín. 256 x 256 px, máx. 5 MB)." (plus "Si
  no eliges una imagen, se guarda solo la forma." with a logo); and the crop box
  says "Ajusta
  el encuadre cuadrado antes de guardar.". The removed internal validation
  detail stays in this document and in `docs/ui-specs/company-identity.md`.
  **UIX-096 (2026-11-16) finishes the layout polish:** the page keeps one
  centered column, widened to `mx-auto w-full max-w-4xl` with `space-y-6` and
  `p-6` cards; the commercial-name card drops the repeated `NOMBRE` sub-label
  and spaces its title, `text-lg` value (`mt-2`) and `text-xs` note (`mt-2.5`)
  (UIX-097 refined this hierarchy);
  and the three shape options are dimmed while no stored logo or selected file
  exists, leaving the explanatory note readable (UIX-097 later tightened this
  into a functional lock). The editor
  script removes that class as soon as a file is chosen and restores it on
  reset when no logo is stored; the individual shape cards no longer apply
  their own opacity, so the dimming is not compounded.
  **UIX-097 (2026-11-16) separates hierarchy and removes invalid actions:** the
  commercial-name card uses an uppercase `text-xs` caption, a `text-xl
  font-bold` value and a `mt-2` note; the shape options are locked with
  `opacity-50 pointer-events-none select-none` and no selected blue border
  until a stored logo or a chosen file unlocks the radios (the hidden `circle`
  is disabled so the chosen shape submits). "Guardar cambios" is
  server-rendered `disabled` and only `updateSubmitState` enables it for a ready
  file or a real shape change; a `<noscript>` fallback keeps the native form
  usable. Vistas previas is never dimmed. The editor now resolves the real file
  input with `form.querySelector('input[type="file"][name="image"]')`; the
  previous hardcoded id did not match the widget's `id_image`, so the whole
  initialization returned before updating the options, the highlight or the
  button.
  **BUG-098/UIX-098 (2026-11-16) finishes the spacing and Cancel state:** the
  commercial-name value gets `mt-2 mb-2.5`, the image label gets `mb-2`, and
  "Cancelar" is a `type="button"` that starts disabled and follows the same
  pending-change rule as "Guardar cambios" (a chosen file or a real shape
  change). Clicking it discards the file, restores the stored shape/editor and
  clears the feedback region and the shared invalid state without navigating;
  it is disabled while a save is in flight. Without JavaScript a `<noscript>`
  link keeps the back navigation and the primary button is hidden.
  Validation/domain errors that
  render feedback answer `200` with the fragment; auth is `403`; success is
  `200 + HX-Redirect`; the no-JS fallback is `400` full page on validation and
  `302` on success. The identity block replaces visible `SnackSales` in the
  43 shell title blocks (base composes the company suffix), the six
  independent pages, the two email templates, the sidebar and the receipt;
  technical identifiers remain. Sidebar logo is 40 px, login 56 px, receipt
  64 px on screen and 24 mm in print, with the initial fallback confined to
  screen navigation and stable dimensions. **Ticket 05 (2026-11-16)** gives
  the shared receipt body its identity header: current display logo at the
  left, the name / number / date in one right-hand block (the previous
  separate number-date row is gone), the `Cliente:` client row, `alt=""`, the
  self-hiding failed image and no initial on paper; without a logo the
  document shows only the name. **BUG-101/UIX-101 (2026-11-17)** fixes the
  editor interaction: a transparent `<cropper-handle action="move" plain>`
  inside the fixed selection makes the pointer drag the image (the selection
  stays non-movable, since `movable` would move the fixed selection and stop
  `cropper-image` from panning); the document CSS paints `grab`/`grabbing`;
  `cropper-image` declares `initial-center-size="contain"`; the file `change`
  validates `.svgz`/format, then `file.size <= 5 MB`, then the raster
  `naturalWidth`/`naturalHeight >= 256`, rejecting inline with a red picker
  border, a cleared input, a restored/empty editor and a disabled save/cancel;
  the help states the minimum; the SVG raster keeps its aspect ratio (shorter
  side 1024, longer side capped at 8192) instead of stretching to a square; the
  selected shape is applied to the selection mask and the three previews with
  the server-owned `rounded-none`/`rounded-[22%]`/`rounded-full` classes; and
  each `transform`/`change` refreshes the previews through a 150 ms debounce and
  a light 128 x 128 canvas, while the 1024 x 1024 export remains save-only.
  **UIX-102 (2026-11-17)** finishes the polish: every client-side file rejection,
  including SVG structure/parse/rasterization, uses the one
  `#company-logo-file-error` slot directly below the picker before the help copy,
  with `border-red-500`, `bg-red-50/30` and `text-sm text-red-600` while the
  `file:` pill stays soft blue; a click on the selector clears the state before
  the dialog returns. The current cropper or placeholder stays visible while a
  new file is validated (`pendingObjectURL`), the source is decoded before the
  swap, and the generated canvas starts `invisible` until
  `cropper-image.$ready()`, so the checkerboard and the empty frame never flash.
  The submit path clears `beforeunload` (`setDirty(false)`) before sending and
  restores it on rejection/export failure, and a successful save renders the
  shared `components/messages.html` banner with the close control and the
  standard 4000 ms auto-dismiss (`messages_auto_dismiss_ms`). **UIX-103
  (2026-11-17)** restores the editor to its empty rest state after every save
  and reset, even when a logo is stored: the placeholder is visible, the editor
  and controls are hidden, no Cropper is built on arrival, the saved logo stays
  in the summary and previews, and the shape options remain enabled with
  Save/Cancel disabled until a new change. The file error gets `mt-1.5` and the
  help keeps `mt-1` in the box -> error -> help order, and "Quitar logo" moves
  next to the current logo summary as a discreet secondary action. **UIX-104
  (2026-11-17)** reuses the same 128 px debounced crop dataURL in the three
  "Forma del logo" card thumbnails (`data-shape-preview-img`), while the top
  "Logo actual" summary keeps the persisted identity; Cancel, a rejection or a
  reset restores the cards to the stored master, or to the gray placeholders
  (`data-shape-preview-placeholder`) when no logo existed. Full
  specification: `docs/ui-specs/company-identity.md`.
- Reusable fragments live in `templates/components/`; HTMX targets a named
  fragment for intra-page interactions (add to cart, search, etc.), never
  for page-level navigation.
- Forms render server-side errors inline, next to the field - no toast-only
  error handling for form validation.
- **Form error state is one transversal contract (UIX-088).** A rejected
  control is server-rendered with `aria-invalid="true"` (Django 6.1 already
  does this for a bound field with errors; a hand-written control such as the
  territory combobox, the audit/inventory search input, the password card and
  the price-grid row declares it explicitly). Its message carries
  `data-field-error` plus `data-field-for="<control id>"` (or
  `data-field-name` when one message belongs to a radio group), so the shared
  controller in `templates/components/form_validation.html` can link the two.
  `templates/components/form_validation_styles.html` paints the standard
  `border-red-500`/`bg-red-50/30` state and its red focus ring from the
  `aria-invalid` attribute before JavaScript runs. The controller, loaded once
  by the shell and by the standalone login/reset pages, adds the class list,
  hides the field's own message on the first `input`/`change`, and sets
  `aria-invalid="false"`; it re-scans after every `htmx:afterSwap` and never
  duplicates a live rule (Alpine's inventory quantity validation stays
  authoritative). A new form field must ship this markup; do not add a second
  modal, toast-only error or per-screen clearing script.
- **Password reset guidance and policy feedback (BUG-114 / SEC-001,
  2026-11-21).** The set-password card renders exactly one grey help line
  under Nueva contraseña (`text-xs text-gray-500 leading-relaxed mt-1.5`)
  from the runtime constant, not a second hardcoded rule: "Usa al menos 15
  caracteres. Evita contraseñas comunes o datos de tu cuenta." It lives in
  `components/password_field.html` through the optional `help_text`/
  `hide_help` parameters, shares `aria-describedby` with the error slot, and
  is hidden while Nueva contraseña has any own error (server flag plus
  `components/password_inline_validation.html`); the first edit restores it.
  A pure mismatch leaves the help visible because the new password is valid
  and the sentence belongs to Confirmar. Policy errors
  render under Nueva contraseña with the compact `text-xs text-red-600`
  contract, the mismatch stays under Confirmar contraseña, and the first
  edit clears the field's red state. Server-side, Nueva contraseña is
  validated before Confirmar: empty or policy-invalid New does not surface
  Confirmar's required/mismatch. The client checks empty/length first,
  blocks a server-rendered New policy error, and only then inspects
  Confirmar. The client counts Unicode code points with `Array.from` and
  reads the minimum from the server-provided `data-password-min-length`; it
  never reimplements the blocklist or similarity rules. Do not add a
  maxlength, an `onpaste` block, a composition requirement or a second help
  paragraph. The full screen contract lives in
  `docs/ui-specs/password-reset.md`. **UIX-124 (2026-11-21)** extends the
  component with opt-in `required_marker` and `help_items`: the "Mi perfil"
  card marks its three fields with the same red `*` as Nombre/Apellido and
  renders the validator texts as `list-disc pl-4 space-y-0.5 text-xs
  text-gray-500` instead of one line. The same script is shared by both
  surfaces (`components/password_inline_validation.html`) and the profile
  adds the current-password empty check before New; the full profile contract
  lives in `docs/ui-specs/my-profile.md`. **UIX-126 (2026-11-21)** moves the
  profile's rules out of the component's help slot into an always-visible
  `password-rules` block referenced through the new `describedby_extra`
  parameter. The component now renders only `errors.0`, and
  `PASSWORD_VALIDATORS` orders length first, so a multi-failure password never
  concatenates sentences. `components/profile_password_draft.html` keeps the
  typed New/Confirm values in browser memory across an htmx validation swap
  (current password always stays empty); success and request errors discard
  the draft. The server still never echoes or stores a password. **UIX-128
  (2026-11-23)** makes the profile defer Confirmar's required/mismatch check
  to the server so New's policy error appears first, and adds
  `components/profile_password_visibility.html`: it stores only the New/Confirm
  eye booleans in `sessionStorage` (`profile_password_visible`), applies them
  through Alpine's reactive `show` only for an error render, and consumes the
  key immediately. Success, reload and clean visits leave the inputs hidden.
  **UIX-130 (2026-11-23)** makes the profile submit fully server-authoritative:
  no client blocking check, one POST, both independent errors in the same
  render, and Contraseña actual cleared and hidden in that render. The reset
  flow keeps its local empty/length/confirmation checks.
- **Every business `<select>` shares one chevron and one right rail
  (UIX-115).** `templates/base.html` styles `#main-content select` with
  `appearance: none`, the same inline SVG arrow at `right 0.75rem center`,
  `background-size: 1rem` and `padding-right: 2.5rem`. The `#main-content`
  scope outranks the `px-3` utility without `!important`; a new filter select
  composes the usual classes and inherits the arrow. Do not re-add a native
  arrow or a per-screen `pr-*` workaround. The contract is pinned by
  `tests/test_select_standard.py`.
- No client-side state management library. If a screen feels like it needs
  one, that is a signal to reconsider the interaction, not to add React.

---

## 19. Definition of Done

A task is not done until, as applicable:

- [ ] Code implements the behavior described in `docs/PRD.md` (referencing the
      `FR-00x`/`BR-00x` IDs it satisfies, where relevant).
- [ ] Tests written and passing (unit and/or integration per Section 12).
- [ ] New or touched tests use the app's `factories.py` for domain object
      setup (Section 11) - no new hand-rolled `_make_x()`-style helpers,
      and no copy-pasted setup across test classes.
- [ ] `ruff check .` and `ruff format --check .` pass.
- [ ] `mypy .` passes with no new suppressions.
- [ ] Migrations included, reviewed, and applied cleanly on a fresh DB.
- [ ] Permission checks verified for both `Vendor` and `Administrator`
      paths where the change touches access control.
- [ ] Audit logging added for any new sensitive operation, per the mapping
      in `docs/PRD.md` Section 15.
- [ ] Documentation updated if the change affects `docs/PRD.md`,
      `docs/spec-mvp.md`, `CONTEXT.md`, an ADR, or this file.

"It works when I click through it" is not sufficient on its own.

---

## 20. AI Agent Rules

1. Read `AGENTS.md` first, then `docs/PRD.md`, `docs/spec-mvp.md`, and
   `CONTEXT.md` for any product/domain question, then the relevant ADR in
   `docs/adr/` before touching architecture-sensitive code (sale lifecycle,
   pricing, receipts, auth, audit). `docs/spec-mvp.md` is where the
   permission catalog, the exact data model, and the Out of Scope list
   live - check it before assuming something is undecided.
2. Understand the owning app/module (Section 5) before modifying it.
3. Do not introduce architecture beyond what Sections 3-4 describe
   (no new layers, no API framework, no message queue) without a new ADR
   proposal presented to the user first.
4. Do not modify business rules (`docs/PRD.md` `FR-00x`/`BR-00x`) unilaterally -
   flag the ambiguity or conflict and ask, per the PRD's own contradiction-
   handling rule.
5. Do not delete or weaken tests to make an implementation pass.
6. Do not ignore `ruff` or `mypy` errors, and do not add suppressions
   without an inline justification comment.
7. Do not add a dependency without the justification described in
   Section 18.
8. Do not perform large refactors without explaining the reason and
   scope first.
9. Keep changes small and independently verifiable; avoid bundling
   unrelated changes in one commit or PR.
10. Run the relevant tests after any code change before considering it done.
11. Explain non-obvious technical decisions in the PR/commit description,
    especially anything touching pricing, sale state, or receipts.
12. Ask when a requirement is ambiguous rather than guessing - the PRD
    explicitly documents open questions (Section 18) and assumptions
    (Section 19); check there before assuming.
13. Never invent business behavior not present in `docs/PRD.md` or an ADR -
    if something seems missing, say so instead of filling the gap silently.
14. Use the English ubiquitous language from `CONTEXT.md` in all code,
    comments, docstrings, and commit messages, even when the surrounding
    conversation is in Spanish.

---

## 21. Technical Decisions Pending

These are open items not yet resolved by an ADR or explicit confirmation
from the business owner. Do not resolve them unilaterally in code - surface
them for a decision first.

*Note:* several items previously listed here (session invalidation on
deactivation, PDF receipts, draft sale state, time limits on modification,
multi-tenancy, offline mode, DIAN integration, payment gateways,
product categories, code-prefix validation, automated receipt delivery,
backup policy) are now **confirmed decisions**, not
open questions - they are explicitly listed as "Out of Scope" in
`docs/spec-mvp.md`. Do not re-litigate them without a new instruction from
the business owner; treat that list as authoritative. (`inventory` left
this list too: a dated scope amendment (2026-10) moved central per-product
stock control into the MVP - ADR 0016, **approved and implemented
incrementally, ticket by ticket**; stock by location/vehicle/vendor,
reservations and demand forecasting remain out of scope. Self-service profile
editing left this list: ADR 0013 reversed its exclusion and it is now in the
MVP. Chart-based dashboards also left this list in part: the dated 2026-10
dashboard scope extension brought a trend, period comparison and top-5 rankings
into the dashboard MVP; the 2026-11-18 decision (ADR 0020) adopts a vendored
Chart.js trend in place of the server-drawn SVG (tickets 02-05 shipped
2026-11-18: chart lifecycle, selection, readout, per-day links, permanent
labels, summary, mobile refinements and the no-JavaScript/failed-load
degradation; browser acceptance executed with recorded evidence).
Charting libraries are therefore no longer blanket out of scope: each new
chart is a new decision with
its own justification, and the comparison series, custom date ranges,
auto-refresh and advanced analytics remain out of scope - see
`docs/ui-specs/dashboard-admin.md` and ADR 0020. The historical
`docs/spec-mvp.md` retains the 2026-10 boundary and is superseded for this
capability by those two documents and its own dated note.)

**Product media serving in production.**
- The current solution and its permission/path rules are Section 3 and
  Section 9. Object-storage runtime serving remains a future decision; it is
  listed with the other provider-dependent items below.

**Proxy error pages (502/503/504/413), request-body sizing and known flow gaps
(documented 2026-11-23; proxy now present, pages still not implemented).**
- Caddy (deployment preparation, 2026-12-11) is now the public proxy, but
  its own 502/503/504 responses are stock Caddy pages, not the branded Django
  document. A request-body ceiling is not configured at the proxy either; the
  application still enforces its 5 MB photo limit in validation. Branded proxy
  pages and an aligned body limit belong to the real TLS/domain deployment, not
  to the application handlers.
- The Group 3 gaps (silent 4xx in cart/export/toggles/permissions/price grid,
  `StockContentionError` in sales/inventory, and the terminal fetch timeout)
  remain independent work with their own transaction and retry analysis. They
  are not part of the error-page implementation and no tickets are created
  here.

**Outbound email provider (password recovery, and later notifications).**
- *Problem:* FR-002 requires password recovery by email; no provider is
  chosen yet.
- *Options:* Django console backend only for dev (already the `.env.example`
  default) plus, for production, a transactional email provider (e.g. a
  low-cost SMTP relay) vs. a dedicated email API service.
- *Trade-offs:* SMTP relays are simpler and cheaper for low volume; email
  API services add a dependency but are easier to extend to WhatsApp/email
  receipt delivery later (Post-MVP, `docs/PRD.md` Section 22).
- *Recommendation:* start with a low-cost SMTP relay in production; revisit
  if/when automatic receipt delivery (Post-MVP) is prioritized.

**Coverage threshold (`fail_under` in `pyproject.toml`).**
- *Problem:* currently set to `75.0`, inherited from a previous project,
  not derived from this project's risk profile.
- *Recommendation:* keep as a starting point, but treat `pricing` and
  `sales` as needing effectively full branch coverage regardless of the
  global number - adjust the global threshold once the initial test suite
  for those two apps is in place.

**Production deployment pending decisions (topology and operations:
Section 3).**
- *Current settings state:* `config/settings/prod.py` with `production` and
  `local-production-test` modes, strict host/secret/email/HTTPS/HSTS
  validation and forced `DEBUG=False`; `config/settings/build.py` as the
  build-only `collectstatic` settings module; manifest+gzip static generation
  during the Docker build; no `prod_static_data` volume and no runtime
  `collectstatic`; `CONN_HEALTH_CHECKS=True` with `CONN_MAX_AGE=60` unchanged;
  API and PostgreSQL receive separate environments; WSGI/ASGI require an
  explicit `DJANGO_SETTINGS_MODULE`; `MAILERS["default"]` is the single
  effective mail configuration and production forces SMTP;
  `.env.production.local.example` allows local verification without real
  secrets. Caddy, media, health, backups and log rotation are Section 3.
- *Still provider-dependent:*
  - real DNS/TLS/domain and the `HTTPS_ENABLED` /
    `TRUST_X_FORWARDED_PROTO` / `CSRF_TRUSTED_ORIGINS` values, plus the HSTS
    `includeSubDomains` and preload decisions; Caddy's ACME email is optional
    and must be added to the Caddyfile global block when wanted;
  - a real SMTP provider and delivery test (the local test uses a dummy);
  - the off-host backup destination, `age` key custody on the restore host, a
    real restore drill and whatever immutability the provider verifies (the
    scripts assume none);
  - object-storage runtime media serving; proxy request-body limit and branded
    proxy error pages;
  - observability/external monitoring, secret rotation, a measured Gunicorn
    worker count (still 3), a separate migration job and host firewall/SSH/MFA.
- *Constraint:* do not add object storage, a real SMTP provider, an external
  monitoring system or a provider-specific backup integration without a
  deployment decision. Do not present the project as fully production-ready
  while these remain open.
- *Build settings guard:* `config.settings.build` is available only with
  `STATIC_BUILD=1` and a `collectstatic` command; it uses a dummy database and
  never sends email. It is not a runtime environment.
- *HSTS check expectations:* `check --deploy` in `local-production-test` keeps
  the HTTP-related warnings (W004/W008/W012/W016) documented; in production
  HTTPS it is error-free, with W005/W021 possible until the domain inventory
  and preload decision exist.

**Time-zone contract of the time-resolved screens and the receipt year (dashboard, audit, export).**
- *Problem:* every period window, daily trend bucket, audit date filter,
  sales-export column and the `ReceiptSequence` year resolves in the
  **active** Django time zone (`timezone.localdate`, `timezone.localtime`,
  `make_aware`, `TruncDate(tzinfo=get_current_timezone)`), which is the
  business zone `America/Bogota` only because `TIME_ZONE` is declared once
  in `config/settings/base.py` and nothing activates another zone per
  request (no `LocaleMiddleware`, no `timezone.activate`).
- *Risk:* adding `LocaleMiddleware` or any per-request zone activation
  (e.g. a future per-user time-zone preference) would silently move every
  window and bucket of the Administrator dashboard, the audit date filters,
  the sales export and the receipt-year boundary, without a single failing
  line of business logic.
- *Guardrail:* do not introduce per-request time-zone activation without an
  ADR that revisits this contract across those surfaces. The suite pins the
  current behaviour (`test_dashboard_periods.py` asserts window bounds are
  aware `America/Bogota` midnights) and the receipt-year boundary test pins
  the 31 December / 1 January split, so a `TIME_ZONE` drift fails tests
  rather than passing silently. See `docs/ui-specs/dashboard-admin.md`.
- *Shared day edge:* a date filter or day summary must not rebuild a local
  midnight by hand. Use `core.local_day.local_day_start`,
  `local_day_end` or `local_day_window`, the one half-open rule the sales
  list/export, audit list, inventory ledger, dashboard windows and Vendor day
  summary share.

**Company name editing from the UI.**
- *Problem:* the approved MVP keeps the commercial name as deployment
  configuration (`COMPANY_NAME`); no in-app name editor was approved.
- *Decision:* do not add one without a new instruction. The
  `company_identity()` composition point and the `CompanyLogo` singleton leave
  room for it, but a future editor needs its own permission/audit decision and
  must not be bundled into `company.manage_logo` silently.
- *Related operational prerequisite:* the media volume must persist and be
  included in the deployment's backups; the backup policy itself remains out of
  scope per `docs/spec-mvp.md`.

**Git branching/PR policy.**
- *Problem:* no explicit team agreement yet, only the default trunk-based
  recommendation in Section 15.
- *Recommendation:* keep the default unless the business owner or a future
  additional contributor needs something more formal.

---

## Agent skills

### Issue tracker

Local markdown files in `.scratch/`. See `docs/agents/issue-tracker.md`.

### Domain docs

Single-context: `CONTEXT.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.
