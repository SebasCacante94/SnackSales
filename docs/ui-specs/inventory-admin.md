# UI Spec: Inventario (Administrador) y disponibilidad del Vendedor

Status: **specified and implemented through ticket 11 - pending product-owner
review.** This is
the interface and interaction specification of the Administrator inventory
module (Existencias, Movimientos, entradas, mermas, conteos y movimientos
históricos de corrección, mínimo por producto, integridad y alertas) plus the
Vendor-side availability
information in the sale flow. The functional decisions were approved with the
product owner over 2026-11 in two interview rounds, but **this consolidated
version is still pending the product owner's final review**; the domain
decisions it depends on are recorded as dated amendments in `docs/PRD.md`
(FR-043, BR-034), `docs/spec-mvp.md` and
`docs/adr/0016-inventory-stock-control.md`.

**No implementation is authorized by this document.** It authorizes writing and
reviewing the spec only: services, migrations, views, forms, templates, URLconf
and tests remain pending an explicit, separate instruction, and this revision
does not grant it. Every section below states whether the behavior is already
backed by shipped domain code or depends on an approved-but-unbuilt service (see
"Domain dependencies").

**Dated implementation note (2026-11).** Separate, explicit instructions were
given ticket by ticket from `.scratch/inventory-admin-ui`; their shipped state is
recorded in each issue file. This note records execution, not a decision on the
review status above. The per-item status lives under "Domain dependencies";
every surface it covers, Vendor availability included, is implemented.

The referent domain design is ADR 0016 (balance + immutable ledger, control
generations, movement kinds). This spec never restates a domain rule as a UI
rule: the server is the authority, and the screen only presents a verdict the
services already produced.

## Scope

In scope (v1):

- **Existencias** (`inventory.stocks`): the Administrator's stock list, with
  per-product state, filters and row actions.
- **Movimientos** (`inventory.movements`): read-only movement history with
  filters.
- **Configurar mínimo**: per-product minimum, inside the row expansion.
- **Conteo** (`inventory.count`) and **Conteo masivo**
  (`inventory.batch_count`).
- **Activar control** (`inventory.activate`) and **Desactivar control**.
- **Historial de existencias** (`inventory.history`): the Movimientos page
  filtered by one product.
- **Integridad**: per-product consistency check and the explicit repair path.
- **Alertas**: sidebar badge, dashboard counters and operation toasts.
- **Vendor availability**: informational, in the sale flow only.

Out of scope (v1, decided):

- Both explicit return doors (`record_sale_return` and
  `register_entry(origin="sale_return")`): no screen and no form. Movements
  still **render** `sale_return` and `receipt` rows when they exist.
- Inventory export, movement editing or deletion, stock by location/vehicle/
  vendor, reservations, demand forecasting, email/WhatsApp notifications,
  polling, WebSockets, product expiry dates, a bulk/global integrity check.
- Any change to `products:list` (the Vendor's read-only catalog).
- A seventh dashboard module card (the inventory counters are the link).

## Navigation and routes

- Sidebar entry **Inventario** in the **CATÁLOGO** group, immediately after
  "Productos", gated by `inventory.view` (`SIDEBAR_ADMIN_NAV` in
  `apps/accounts/navigation.py`; no new category is introduced).
- The entry opens **Existencias**. From its header there are links to
  **Movimientos** and to **Conteo masivo**.
- Every page extends `templates/base.html` (Application Shell, ADR 0006),
  declares `active_nav` (the inventory item) and sets `data-page-title` on its
  `<main>`. HTMX navigates within the shell through the existing
  `hx-select="#main-content"` mechanism.
- No tabs, no side panels, no client-side routing, no second shell.
- Proposed URL names (namespaced, resource oriented):
  `inventory:stocks`, `inventory:movements`, `inventory:count`,
  `inventory:batch_count`, `inventory:activate`, `inventory:history`.
  Row expansions are fragment endpoints on the same resources (see "Row
  expansion").
- The confirmation dialog is the shared `templates/components/status_modal.html`
  rendered once by the shell. Screens never include it, never pass a
  show-modal flag, and never use `hx-confirm` or `window.confirm`.

## Stock state (single definition)

The state of a product is one closed vocabulary, defined once in the domain
(`apps/inventory/services.py`, to be added) and reused by every surface:

| State | Condition |
|---|---|
| `uncontrolled` | stock control is not active: **no `StockLevel` row exists** for the product, **or** the row exists with `is_active == False` (control deactivated; the row is frozen, never deleted) |
| `out_of_stock` | control active and `quantity == 0` |
| `low` | control active and `0 < quantity <= min_level` |
| `normal` | control active and `quantity > min_level` |

- **What "uncontrolled" means at the row level.** The domain has no separate
  "tracked" flag: `StockLevel.is_active` *is* the control flag (there is no
  `is_tracked` field). So `uncontrolled` covers exactly two situations - the
  product never had its control activated (no row), and the product whose
  control was deactivated (row present, `is_active = False`, balance frozen and
  readable). Both are the same state for every surface: `Sin control`, an empty
  balance in the list, no alert, no counter, no Vendor availability. The frozen
  row still carries `quantity`, `min_level`, `control_generation` and its
  movement history, which is why `Historial` and `Activar control` stay
  available while counting, entry, loss, minimum and integrity do not.
- The pure predicate receives the control flag explicitly:
  `stock_state(quantity: int | None, min_level: int | None, *, is_control_active: bool)`.
  It never infers `uncontrolled` from `quantity == 0`; the control flag is
  evaluated **first** and short-circuits, so an absent balance is not a zero
  balance.
- `min_level == 0` can never produce `low` (with `quantity > 0` it is always
  `normal`). Only `quantity == 0` reports `out_of_stock`.
- `with_stock_state(queryset)` annotates the same classification in SQL
  (`Case/When` over the joined `StockLevel`), so lists, chip counters, the badge
  and the dashboard filter and count in the database. Both paths must agree: a
  test asserts parity over a value matrix, including `min_level == 0`, `0`, and
  uncontrolled products.
- **Templates never compute a state or compare a quantity against a minimum.**
  They render the state the annotation or the service produced.
- **Uncontrolled is not out of stock.** A product without active control shows
  `Sin control` and an empty balance; it is never counted as agotado, never
  alerts, and never appears as unavailable in the sale flow.
- Counter scope (badge, dashboard, chips of alert): products with control
  active **and** `Product.is_active` true, in `out_of_stock` or `low`. A
  commercially inactive product keeps its state in the table but never enters a
  counter, the badge, an alert or the Vendor availability. The dashboard note
  **"N productos con control activo"** uses that same scope, so it counts only
  controlled **catalog-active** products and never a commercially inactive one -
  otherwise the note would describe a population larger than the one the two
  alert counters are drawn from. A commercially inactive product with control
  active therefore appears in Existencias (dimmed, chip `Producto inactivo`) and
  in no counter anywhere.

## Existencias (`inventory.stocks`)

Page title: **Existencias**.

### Columns

| Column | Content |
|---|---|
| Producto | Name, with the optional `code` as a secondary line |
| Existencia | Balance in whole units, `1.250` format; `—` when uncontrolled |
| Mínimo | `min_level` in the same format; `—` when uncontrolled |
| Estado | Chip: Agotado / Existencia baja / Normal / Sin control |
| Último movimiento | `MAX(StockMovement.created_at)` of the product, local time, `dd/mm/aaaa hh:mm`; `—` with no movements |
| Acciones | See "Row actions" |

- The column is **"Último movimiento"**, not "Última actualización": the value
  comes from the ledger and does not cover configuration changes (minimum,
  control activation/deactivation).
- `Último movimiento` is resolved with **one correlated aggregate in the list
  queryset** (`Subquery(Max("movements__created_at"))` or equivalent), never a
  query per row.
- Quantities are integers with a dot thousands separator (`1.250`), never
  decimals and never currency symbols. A delta is rendered with its ASCII sign
  (`+12`, `-3`, `0`).

### Composition

- **All products appear**, including those without control (`Sin control`, empty
  balance) and commercially inactive ones. A commercial inactive product is
  dimmed and carries the chip **Producto inactivo** in addition to its state
  chip; its physical stock stays fully visible. When both chips are present,
  the Estado cell stacks them vertically in a compact, controlled-width
  column so the catalog status cannot widen the Último movimiento or Acciones
  columns.
- Order: `out_of_stock` first, then `low`, then `normal`, then `uncontrolled`,
  and by name inside each group. The order is the order of attention.
- Filters (chips with counters): **Todos**, **Agotado**, **Existencia baja**,
  **Sin control**. Chip counters reflect the active search and the same base
  queryset, so the number shown is the number the filter would return.
- Search: case-insensitive substring over product name and `code`.
- Pagination: the shared `components/pagination.html` component and the same page size as the Auditoría and Ventas lists (25, UIX-091). The bar hides while the filtered set fits on one page; its links preserve the search and chip and swap only `#stock-results`, so the draft markers re-initialize with the rows.
- Empty states: no products in the catalog ("Todavía no hay productos
  registrados.") versus no rows for the filter/search ("No hay productos que
  coincidan con el filtro.").

### Row actions

| Action | Effective permission | Shape |
|---|---|---|
| Entrada | `inventory.adjust` | row expansion |
| Merma | `inventory.adjust` | row expansion |
| Conteo | `inventory.adjust` | page (`inventory.count`) |
| Historial | `inventory.view` | page (`inventory.history`) |
| Configurar mínimo | `inventory.configure` | row expansion |
| Verificar integridad | `inventory.view` | inside the Configurar expansion |
| Reparar saldo | `inventory.adjust` | inside Configurar, only when verdict is `balance_divergence`, after the shared confirmation dialog |
| Activar control | `inventory.configure` | page (`inventory.activate`), only for uncontrolled rows |
| Desactivar control | `inventory.configure` | inside the Configurar expansion, after the shared confirmation dialog |

- An action whose permission is not effectively held is **not rendered** on the
  row (the endpoint still denies it with 403).
- Uncontrolled rows offer only **Activar control** and **Historial**; the
  movements of a frozen generation remain readable. Counting, entry, loss,
  minimum and integrity require active control and are not offered.
  A crafted request to the Configurar expansion of an uncontrolled Product
  shows the activate-first explanation and no field, and its POST is refused
  with `StockControlInactiveError`, never creating a balance row.
- Commercially inactive rows keep every physical action the permissions allow
  (entry, loss, count, deactivation). Their inactivity is commercial, not
  physical, and it never hides their stock.

### Row expansion

- Entry, loss and Configurar open **inside the table**: the row's
  `<tr>` is replaced by a pair of rows (the summary plus a detail row) through a
  fragment response, so the filters, the search, the page and the surrounding
  table survive the interaction.
- Only one row is open at a time; opening another closes the previous one.
- Re-clicking the currently open action toggles its detail row closed without
  requiring Cancelar. The open action exposes `aria-expanded="true"`, a
  subtle active treatment and an operation-specific `title`; changing to
  another action replaces the open row and its active treatment.
- The active close trigger is local-only and does not retain HTMX request
  attributes, preventing a close click from immediately reopening the panel.
- Each form shows the **balance at the moment of opening** ("Existencia actual:
  12") and never claims it is live.
- Entry and loss forms show a client-side projected balance while typing, with
  the resulting stock state rendered as the same semantic pill as the Estado
  column (Normal green, Existencia baja amber, Agotado red, Sin control gray).
  The count page shows the same preview from the typed absolute count. A
  negative projection is marked invalid immediately, but the server remains
  authoritative for all writes and domain validation.
- Field contract, mirroring the services exactly:
  - **Entrada**: `quantity` (whole, `> 0`), `note` (optional). Creates a
    `receipt` with `origin="general"`.
  - **Merma**: `quantity` (whole, `> 0`), `note` (optional). Creates a negative
    `loss`.
  - **Configurar**: `min_level` (whole, `>= 0`, default the current value),
    plus the control and integrity actions of that product.
- On success: the row returns collapsed, re-rendered with the new balance, state
  and "Último movimiento", and the operation message appears (see "Alerts").
- On a domain error: the expansion stays open with the service's message inline
  and no write happened. On a form error: the message is attached to the field
  and is dismissed when the user starts correcting that field; the next
  submission remains server-validated.
- Forms are HTMX posts; a non-HTMX submission falls back to a normal POST plus
  PRG redirect, so the screen works without the fragment path.
- *(Dated amendment 2026-11, ticket 03 of `.scratch/inventory-admin-ui`: the
  Entrada and Merma panels are implemented as `inventory:entry` and
  `inventory:loss`. Each opens the same row pair, records through the shipped
  service (`register_entry(origin="general")`, `register_loss`), collapses with
  the new balance, state and last movement, and announces the resulting balance
  and state. The two actions are offered only on a row with active control and
  only to a viewer holding `inventory.adjust`; the endpoint re-checks both.)*
- *(Dated amendment 2026-11-13, UIX-073: the redundant Corrección action is
  retired from the screen. Its row trigger, form, URL (`inventory:correction`)
  and visible option in the Movimientos kind filter are gone; Entrada, Merma
  and Conteo cover the physical cases it used to express. Historical
  `correction` movements remain in the ledger, keep their label, and are
  readable under "Todos" and in each product's history. A legacy
  `?kind=correction` filter degrades to the unfiltered list instead of failing.
  The live preview of Entrada, Merma and Conteo now labels the arithmetic
  "Existencia resultante: N und." and renders the resulting state with the
  shared semantic pill, rather than a neutral text line.)*
- *(Dated amendment 2026-11, UIX-029: the optional `note` of the physical-operation
  forms (Entrada and Merma today) is a bounded justification of **500
  characters**. The form
  field's `max_length` renders the native `maxlength` attribute, so the
  browser stops an excess before submission, and the server rejects a crafted
  over-limit post with "La nota no puede superar los 500 caracteres
  (actualmente tiene X caracteres)." attached inline to the field, writing no
  movement. The shared field partial renders a live counter below the
  textarea (`0 / 500 caracteres`), amber during the last 20 characters and red
  at zero; the ceiling comes from the form field, never a second number in the
  template. The `StockMovement.note` column stays a `TextField`, because the
  ledger also carries service-generated notes.)*
- *(Dated amendment 2026-11-13, BUG-074: the movement forms prevent an
  operation that cannot succeed before it is sent. Entrada enables its submit
  only for a whole quantity `>= 1`; Merma only for `1 <= quantity <=` the
  balance the panel opened with, and while the typed value exceeds it states
  in red **"No puede superar la existencia actual (N und.)"** with the same
  balance the panel shows; Conteo only for a whole count `>= 0`. The quantity
  inputs reject `.`, `,`, `-`, `+` and `e` at the keyboard, the disabled state
  reduces the button's opacity, and the submit event is cancelled while the
  value is blocked (an `Enter` included). This is prevention only: the server
  keeps every rule and still refuses a crafted or JavaScript-free
  submission.)*
- *(Dated amendment 2026-11-13, UIX-075: the quantity block is refined around
  one shared component, `templates/inventory/panels/_quantity_field.html`,
  used by Entrada, Merma and the individual Conteo page. The label carries the
  concise rule - **"Cantidad a ingresar (mín. 1)"**, **"Cantidad a descontar
  (máx. N)"** with the balance at opening, **"Conteo físico real en bodega (0 o
  más)"** - and the help text stays to one short sentence. A single
  `#cantidad-feedback` slot alternates between the gray help text and the red
  `font-medium` error, so a value never shows two messages; the server's field
  error occupies the same slot and is dismissed on the first edit. The input
  carries native `min`/`max`/`step`, so its `:invalid` state paints
  `border-red-500 bg-red-50/40`; `:aria-invalid` exposes the Alpine predicate.
  The input and projection share one compact row
  (`flex flex-wrap items-center gap-4`) as **"Existencia: N → M und."** with
  the projected figure bold and the shared semantic pill; the line reserves its
  height while empty or invalid (`invisible`), so typing no longer pushes the
  Note field or the products below. This supersedes the stacked "Existencia
  resultante: N und." preview of UIX-073.)*
- *(Dated amendment 2026-11-14, BUG-076 / UIX-076: the gray help class is
  rendered statically on `#cantidad-feedback` and Alpine only toggles the red
  state through an object binding, so a direct Merma → Entrada swap can never
  leave the swapped help text inheriting the browser's black default while
  the new subtree initializes. The input and projection sit in the same
  compact `flex flex-wrap items-center gap-4` row: the projection starts one
  gap after the field, never after a wide label column, and wraps below it on
  narrow screens without changing the row's reserved height. The row's action
  bar marks the open inline panel with exactly one soft pill
  (`bg-blue-50 text-blue-700 font-semibold px-2 py-0.5 rounded`,
  `data-active-action="true"`); inactive actions keep the same box size so
  switching actions does not shift the bar.)*
- *(Dated amendment 2026-11-14, UIX-077: the active pill gains real contrast
  over the expanded row - `bg-blue-100 text-blue-800 ring-1 ring-inset
  ring-blue-300 font-semibold` - and every row action, active or not, uses the
  same `rounded-md px-2.5 py-1`, so the mark is unmistakable without moving the
  bar. The projection gets its own white capsule
  (`bg-white border border-gray-200 rounded-md px-3 py-1.5 shadow-sm`) and the
  input-to-projection gap grows to `gap-5`, balancing proximity with a clear
  seam between the editable field and the calculated result.)*
- *(Dated amendment 2026-11-14, UIX-079: the desktop separation between the
  quantity input and the projection capsule is widened to `sm:gap-12` (48px),
  applied directly to the flex row that wraps both elements; narrow screens
  keep `gap-5` (20px) so the capsule still wraps cleanly. The extra breathing
  room stops the two bordered boxes from reading as one block and aligns the
  capsule's start with the EXISTENCIA column above.)*
- *(Dated amendment 2026-11-14, UIX-080: the quantity labels drop their
  parenthetical bounds. They read **"Cantidad a ingresar"**, **"Cantidad a
  descontar"** and **"Cantidad física contada"**; the current balance is
  already visible in the row and above the form, and the client guard states
  the violated bound only when it is exceeded. The native `min`/`max`/`step`
  attributes, the help sentences and the rest of the layout are unchanged.)*
- *(Dated amendment 2026-11-14, BUG-081 / UIX-081: the Configurar minimum
  adopts the movement forms' integer guard. Its input carries `min="0"`,
  `step="1"`, `inputmode="numeric"`, the shared keydown/paste rejection of
  everything outside digits 0-9, and the spinner-free field class. Its
  `minimumLevel` component disables **Guardar** while the value is empty,
  fractional or negative, and the single `#minimo-feedback` slot keeps its
  static gray help class, switching to red
  **"Ingresa un número entero igual o mayor a 0."** only while invalid. The
  required field makes the empty state natively `:invalid`, so the border also
  turns `border-red-500 bg-red-50/40`; the server keeps the `>= 0` rule.)*
- *(Dated amendment 2026-11-14, UIX-082: every numeric input in the module
  (Entrada, Merma, Conteo and the Configurar minimum) drops the native focus
  outline and uses one semantic ring. Valid focus is
  `focus:border-blue-500 focus:ring-2 focus:ring-blue-500/20`; invalid focus is
  `invalid:focus:border-red-500 invalid:focus:ring-red-500/25`, which
  out-specifies the blue classes, so the red border and halo remain visible
  while the operator is still typing.)*

## Conteo individual (`inventory.count`)

- Its own page: it is the operation that rewrites the balance, and it deserves
  the reading space.
- Opening shows: product, **"Existencia actual registrada: N unidades"** and
  the count field (`count`, whole, `>= 0`). The balance is the one recorded
  when the screen opened, and the page says so in business terms; it never
  speaks of a backend or a "server".
- **The physical count is authoritative at registration.** There is no
  `expected_quantity` and no optimistic guard; the screen never promises to
  detect a balance that changed while the Administrator was typing.
- After saving, the page reports the result **against the balance the system
  actually had**: "Conteo registrado con éxito. Nueva existencia: 10
  (Anterior: 12 | Ajuste: -2 unidades)." A zero difference is reported as
  "Sin ajuste" and the movement is kept as evidence.
- A definitive result is not a terminal page: it offers **Volver a
  Existencias** as the primary action and **Registrar otro conteo** (a fresh
  form with a new operation key, preserving the list state) as the secondary
  one. An uncontrolled Product, which has no form, offers the list exit as its
  clear primary action.
- A `conflict` result is shown with the BR-032 meaning only: the same operation
  key was already recorded for that product **with different content**. It is
  never used to represent a concurrent balance change.
- The count is submitted with an operation key (see "Count draft"), so a retry
  is idempotent instead of a second movement.
- *(Dated amendment 2026-11, ticket 04 of `.scratch/inventory-admin-ui`: the
  page is `inventory:count` (`/inventario/<product>/conteo/`) and requires
  `inventory.adjust`, and - like the row-expansion endpoints - `inventory.view`
  as well: it reads the Product's balance and its exits return to Existencias,
  so an adjust-only account would only find 403s. The seeded Administrator
  holds both. Every accepted submission redirects to the
  page with a signed token bound to the acting user and the Product, carrying
  the previous balance, the counted quantity and the signed difference; a
  conflict page keeps the submitted count and the operation key. The draft
  lives in `sessionStorage` under
  `inventory.count.draft.<userId>.individual:<productId>`, stores only
  `{quantities, operationId, savedAt}` - never the system balance - mints the
  key once per rendered form (the draft adopts it, so even a JavaScript-free
  submission is idempotent), reuses it on restore and retry, and is cleared
  only by an `applied`/`already_applied` answer for that same key or the
  explicit discard; a connection error or an uncertain response keeps both
  the draft and its key. The "sin enviar" notice belongs to a page opened
  fresh from storage, never to the answer to a submission.)*
- *(Dated amendment 2026-11, UIX-024/UIX-025: the count screen stops exposing
  backend vocabulary - "Existencia actual registrada" and "Saldo al abrir esta
  pantalla" replace the server wording - and a definitive result offers
  **Volver a Existencias** as a primary button plus **Registrar otro conteo**
  as its secondary action instead of a lone text link. On the individual count,
  the restore notice and the **Descartar borrador** action merge into one
  banner: "Se restauró un borrador guardado en este navegador. Revísalo antes
  de guardarlo." on a fresh page, and "Borrador de este conteo guardado en el
  navegador." when a submission answer keeps it. The Existencias row marks a
  Product with a local individual draft with a **Borrador** badge, read from
  `sessionStorage` by the page's own Alpine component; the marker is
  presentation only, adds no query and is rendered only for an
  `inventory.adjust` holder.)*
- *(Dated amendment 2026-11-13, UIX-075: the count field is the shared
  `_quantity_field.html` block. Its label reads **"Conteo físico real en
  bodega (0 o más)"**, its help text is "Reemplaza la existencia registrada.",
  and it renders the same one-slot feedback, red `:invalid` border and
  right-aligned **"Existencia: N → M und."** projection as Entrada and Merma.)*
- *(Dated amendment 2026-11-14, UIX-083: the page leaves the narrow centered
  column for the administrative grid (`max-w-3xl w-full`, no `mx-auto`) and
  opens with the blue **← Volver a Existencias** link. The product card is a
  responsive three-column summary - current existence, configured minimum
  (or **Sin control** for an uncontrolled Product) and the current state badge
  from `stock_state` - with the balance-replacement note below it. The local
  draft now has two presentations: a draft restored on open, or kept after a
  submission, keeps the top banner, now horizontal from `sm` up with its
  discard action on the right; a draft saved during the visit reports
  **"Borrador guardado · Descartar"** inside `#draft-inline-status` in the
  form card's header, so the debounced save never moves the input. The form
  adds the optional **Nota (opcional)** field ("Motivo o detalle del
  conteo", 500 characters, the shared per-field counter) and carries it into
  `register_count`, where the ledger row keeps it and the BR-032 replay
  comparison includes it. The integer guard, `>= 0` rule, projection capsule
  and the submit disabled on an empty field are unchanged.)*

## Conteo masivo (`inventory.batch_count`)

- Its own page, reached from the Existencias header.
- It lists **all** products as one shelf walk: `Producto`, `Existencia del
  sistema`, `Conteo`, `Resultado`. The table uses a fixed layout with
  `Producto` 35%, `Existencia` 20%, `Conteo` 20% and `Resultado` 25%, so a
  long conflict or error sentence wraps inside its own column and never
  redistributes the grid.
- Products with control active are editable. Products **without** control are
  rendered disabled with the reason "Sin control activo: actívelo primero".
  Counting never activates control and never opens a generation; activation
  stays an explicit, separate operation.
- Commercially inactive products appear with the **Producto inactivo** chip and
  are countable (physical reality), but do not count as alerts.
- One submission carries one `operation_id`; each product is one transaction.
- A successful submission follows **Post/Redirect/Get**: the POST writes and
  answers `302` to a clean GET carrying a one-shot, session-bound result token.
  Refreshing the result page is a transparent GET with no browser resubmission
  warning and no second movement.
- The summary is four compact counters - **Aplicados** (green), **Ya
  aplicados** (blue), **Conflictos** (amber) and **Errores** (red) - not one
  line of prose.
- Results are per row, with the four BR-032 categories: **Aplicado**, **Ya
  aplicado**, **Conflicto**, **Error**, each rendered as a coloured badge with
  its detail in secondary text. An error row never discards the rows that
  applied. A negative count shows the compact sentence "Debe ser mayor o igual
  a 0." and keeps the service's full explanation in the badge tooltip.
- The count field is preventive: `type="number"`, `min="0"`, `step="1"`, and a
  keydown guard refuses `-` and `+` before they reach the server. An invalid
  value paints the field red (`border-red-500 bg-red-50`, `aria-invalid`),
  while the server still re-validates every crafted submission.
- An applied or already-applied row leaves its count field **empty and
  editable**, so the next shelf walk starts without a manual reload. A conflict
  or an error keeps the submitted value for correction. The screen keeps **no
  browser draft**: its result table is the record, and leaving the page starts
  a clean form.
- A product repeated in one batch is refused for that product (every one of its
  rows is `conflict`); the screen prevents that by construction (one field per
  product).
- *(Dated amendment 2026-11, ticket 05 of `.scratch/inventory-admin-ui`: the
  page is `inventory:batch_count` (`/inventario/conteo-masivo/`) and requires
  `inventory.adjust` and - like the individual count - `inventory.view` as
  well: it reads every Product's balance and both of its exits return to
  Existencias. One normal POST (opting out of the shell's `hx-boost`) carries
  one operation key and hands the per-row classification to the redirected GET;
  a form-shape error answers 400 and applies nothing, while a per-Product
  domain refusal is a 200 row classified `error`. The per-user batch draft
  described in the original ticket is **superseded** by the UIX-026/BUG-027/
  BUG-028 amendment below. An uncontrolled row renders its field disabled with
  the activate-first note; a crafted POST still reaches the service and becomes
  that row's `error`. The Existencias header offers the link only with
  `inventory.adjust`, carrying the list state back.)*
- *(Dated amendment 2026-11, UIX-026/BUG-027/BUG-028: the batch screen keeps
  **no local browser draft** - no `sessionStorage` key, no restore banner, no
  discard action. A successful POST redirects (PRG) with a one-shot
  session-bound result token; the GET renders the summary and per-row badges
  once, then a refresh shows a clean form. Applied and already-applied rows
  return an empty editable field; conflict and error rows keep the submitted
  value. The four summary counters are colour-coded cards. This supersedes the
  `inventory.count.draft.<userId>.batch` clause of ticket 05.)*
- *(Dated amendment 2026-11, UIX-055: the batch table is `table-fixed` with
  `Producto` 35%, `Existencia` 20%, `Conteo` 20% and `Resultado` 25%, so a long
  result sentence wraps without moving the other columns. A negative count
  renders the short "Debe ser mayor o igual a 0." while the badge tooltip keeps
  the service's full sentence; the affected input carries the red invalid
  treatment. Each count input is `type="number"`, `min="0"`, `step="1"`, with a
  keydown guard against `-` and `+`; native `:invalid` styling covers a pasted
  value, and the server rule remains the authority.)*

## Activar control (`inventory.activate`)

- Its own page, and only for products whose control is not active.
- It explains, before the field: that activation opens a new **control
  generation**; that the count typed here is the physical truth from which the
  balance starts; and, on reactivation, that the frozen balance will be bridged
  by an `initial` movement (`delta = count - frozen balance`) and that the
  previous movement history is kept untouched.
- Fields: `count` (whole, `>= 0`) and optional `min_level` (whole, `>= 0`).
  An omitted minimum uses `0` on a first activation and preserves the frozen
  minimum on reactivation. Then a normal form POST (no confirmation dialog:
  the dialog confirms an operation without input, this form has inputs).
- On reactivation the page shows the frozen balance next to the fields.
- If control is already active (including a lost race), the page states "El
  control ya está activo" and offers no form; `StockControlAlreadyActiveError`
  maps to that state, never to a 500.
- *(Dated amendment 2026-11, ticket 06 of `.scratch/inventory-admin-ui`: the
  page is `inventory:activate` (`/inventario/<product>/activar/`) and requires
  `inventory.configure`, and - like the row-expansion endpoints and the count
  pages - `inventory.view` as well, because it reads the frozen balance and its
  exit returns to Existencias. The link is offered only on an uncontrolled row
  of the Existencias actions column, carries the active list state, and is a
  normal page navigation (never a fragment). The form opts out of the shell's
  `hx-boost`; a refused count answers `400` with the service's sentence inline,
  and an accepted activation redirects to Existencias with a signed one-shot
  notice carrying the resulting balance and state. On reactivation the page
  shows the frozen balance next to the field ("Existencia congelada: N"), the
  configured minimum that is kept (including a configured `0`, which is
  configuration rather than an absent value), and the fact that the `initial`
  movement bridges the frozen balance while the previous history stays
  untouched; the optional minimum is saved in that same transaction and an
  explicit change emits `STOCK_MINIMUM_LEVEL_CHANGED`; the arithmetic belongs
  to `activate_stock_control`. An
  already-active Product - a fresh page, a stale tab whose race was lost, or a
  second submit - renders "El control ya está activo" with no form, answers
  `200` (the control state is consulted before the submitted values, so even
  an invalid stale body is explained rather than refused), and writes no
  movement and no audit row. Activation itself remains the shipped service's
  act: one `initial` movement of `count - frozen balance`, a balance equal to
  the count, and `STOCK_CONTROL_ACTIVATED` with the actor in the same
  transaction.)*

## Desactivar control

- Trigger inside the Configurar expansion, guarded by the shared confirmation
  dialog (`data-confirm-open`, `tone="danger"`).
- Consequence text: freezes the balance at its current value, stops sale
  deductions, keeps the ledger and the minimum, and states that reactivation
  will require a new physical count.
- The dialog is the only confirmation; the service is idempotent and writes no
  audit row when there was nothing to freeze, so a double submit is harmless.
- *(Dated amendment 2026-11, ticket 06 of `.scratch/inventory-admin-ui`: the
  endpoint is `inventory:deactivate` (`/inventario/<product>/desactivar/`),
  `POST` only, and requires `inventory.configure` plus `inventory.view`. The
  shared dialog posts to it in its HTMX mode from inside the Configurar
  expansion of a controlled row; an HTMX answer is the results region with the
  row collapsed and the operation announced, while a plain browser post takes
  the redirect-after-post path with the same signed notice. The service
  freezes the balance without deleting the row, its movements or its minimum,
  and a repeated submit is the same idempotent no-op - no second
  `STOCK_CONTROL_DEACTIVATED` row and no movement - reusing the operation's
  sentence rather than deriving "did this call freeze anything" from a read
  taken outside the service's row lock. The trigger is not
  rendered on an uncontrolled row (there is nothing to freeze), and the
  physical-operation panels never carry it - it belongs to Configurar alone.
  After the operation the Existencias row renders `Sin control`, an empty
  balance, the actions appropriate to the new state (`Activar control`
  offered, entry/loss/count hidden) and the last movement the
  frozen generation left.)*

## Configurar mínimo

- Inside the Configurar expansion, for controlled products only.
- Field: `min_level` (whole, `>= 0`), help text: "Si la existencia es igual o
  menor que este valor, el producto se marca como existencia baja. Un mínimo de
  0 desactiva el aviso."
- Saved through the new domain service `set_minimum_level` (see "Domain
  dependencies"), gated by `inventory.configure`.
- A save that does not change the value writes nothing and emits no audit row;
  the screen says "El mínimo no cambió" instead of pretending to have saved.
- A crafted request to the Configurar expansion of an uncontrolled Product
  shows "Active el control para definir un mínimo" and no field; the row itself
  does not offer Configurar, and a minimum is never stored without a
  `StockLevel` row.
- Deactivating control keeps the minimum; a reactivation brings it back with the
  frozen balance's row.

## Integridad

- Trigger: **Verificar integridad**, inside the Configurar expansion, per
  product. No global or bulk check exists: each verdict is per product and each
  one writes its own audit row.
- **Visible and executable with `inventory.view`**, honoring the shipped
  contract of `check_stock_consistency`. Writing a `STOCK_INTEGRITY_CHECKED` row
  does not make it an adjustment: it is a diagnosis that changes neither the
  balance nor the ledger.
- Result, inline: the verdict label and its two numbers ("Saldo guardado: 12 ·
  Suma del libro: 10"). Verdicts: **Coherente** (`consistent`), **Saldo
  divergente** (`balance_divergence`), **Cadena corrupta** (`chain_corruption`),
  **Movimientos huérfanos** (`orphan_movements`).
- **Reparar saldo** appears only when the verdict is `balance_divergence` **and**
  the viewer holds `inventory.adjust`, behind the shared confirmation dialog
  (the number is recomputed from the ledger and the repair is audited).
- `chain_corruption` and `orphan_movements` are incidents: the screen explains
  that the ledger does not add up with itself, states that it is not repaired
  automatically, and offers no action. The repair endpoint refuses them with
  `StockLedgerCorruptError`.
- *(Dated amendment 2026-11, ticket 07 of `.scratch/inventory-admin-ui`: the
  shipped surfaces are `inventory:integrity`
  (`/inventario/<product>/integridad/`, `POST` only, requires
  `inventory.view` alone) and `inventory:repair`
  (`/inventario/<product>/reparar/`, `POST` only, requires `inventory.view`
  plus `inventory.adjust`). Verification re-renders the Configurar expansion
  with exactly one verdict and its two numbers. The section renders the
  diagnosis for a controlled row and the activate-first note for an
  uncontrolled one; for a viewer holding only `inventory.view` the minimum
  form and the control actions stay absent, because those are other
  codenames' operations. The trigger itself lives inside the
  `inventory.configure`-gated expansion established by ticket 02, so a
  viewer without that codename reaches the same verdict by posting to the
  endpoint; the endpoint's own gate remains `inventory.view` alone. The
  verdict's `STOCK_INTEGRITY_CHECKED` row is
  written by the service in the same transaction as the diagnosis, and the
  check touches neither the balance nor the ledger. **Reparar saldo** is a
  `type="button"` trigger inside the same section, carrying the shared
  `data-confirm-*` contract (`tone="danger"`, target `#stock-results`); it is
  rendered only for `balance_divergence` and only for `inventory.adjust`.
  A successful repair answers the collapsed row, whose balance now equals the
  ledger sum and whose state is reclassified, with the resulting balance
  announced through the same signed notice as the other operations; a plain
  browser post takes the redirect-after-post path. Both incident verdicts
  render the microcopy "El libro no cuadra consigo mismo. No se repara
  automáticamente; requiere revisión técnica." and offer no action; a crafted
  repair POST on an incident answers with the `StockLedgerCorruptError`
  sentence inline, leaves balance, ledger and audit trail untouched, and the
  endpoint denies a viewer without `inventory.adjust` with `403` regardless of
  what the row renders.)*

## Movimientos (`inventory.movements`)

Page title: **Movimientos**. Read-only: no editing, no deleting, no row actions.

| Column | Content |
|---|---|
| Fecha y hora | Local time, `dd/mm/aaaa hh:mm` |
| Producto | Name (with `code` as secondary text) |
| Tipo | The model's Spanish label, unchanged |
| Cambio | Signed delta, `+12` / `-3` / `0` |
| Saldo resultante | `balance_after` |
| Referencia | The Sale number when the movement carries one; `—` otherwise |
| Autor | Full name of the actor, or `—` when `actor` is null (system/sale-derived rows) |
| Nota | The stored note, truncated with the full text available on hover/focus; `—` when empty |

- Filters: **producto** (search by name/code), **tipo** (the nine kinds below),
  and a **date range** defaulting to the current month. The date rules are the
  ones the sales and audit screens already share: no date after today, no
  inverted range, pickers bounded accordingly, and the same wording for each
  error.
- No actor filter in v1 (the actor is in the row).
- Pagination as in Auditoría. **Order, deterministic:** newest first,
  `ORDER BY created_at DESC, seq DESC, id DESC`.
  - `created_at` is the movement's own timestamp (`auto_now_add`) and
    `StockMovement.Meta.ordering` is `["created_at"]`; the screen only reverses
    it.
  - `seq` is the ledger's **per-product** counter, counted from 1 and assigned
    under the Product's balance-row lock (the global lock order of ADR 0016), so
    it is the authoritative order **within one product** and the correct
    tiebreak when two movements of the same product share a timestamp. It is
    **not** a global sequence (every Product restarts at 1) and it has no
    database uniqueness constraint, so it cannot order the cross-product list by
    itself - using it alone would interleave unrelated products arbitrarily.
  - `id` is the UUIDv7 primary key: unique and time-ordered. It closes the
    order, so no two rows can tie and pagination can never repeat or skip a
    movement.
  - **Historial de existencias** is a single product, so it orders by the
    ledger's own `seq DESC` (no timestamp tiebreak needed): there, `seq` is
    exact by construction.
  - No ordering by `balance_after`, no renumbering and no "last N per product"
    semantics: the screen reads the order the domain already defines and never
    invents one.
- Counters or totals are not offered: the ledger is a list of facts, not a
  balance to sum on screen.

**Sale reference and the real access contract.** The reference is rendered as a
link to `sales:admin_sale_detail` only when that viewer would actually reach the
Sale: `sales.view_all`, **or** the movement's Sale belongs to the viewer and
they hold `sales.view_own`. `sales:admin_sale_detail` is gated by
`require_any_catalog_permission("sales.view_own", "sales.view_all")` and
`_load_sale_for_actor` answers a non-owner without `sales.view_all` with **404**
(not 403), so the rule is per Sale, not per codename. The Vendor-only
`sales:detail` route is not the target: it requires `sales.view_own`, so it
would deny an Administrator holding only `sales.view_all`. In every other case
the Sale number is plain text. A link that would 404 is never rendered. The
rule lives once in `apps/sales/access.py` (`can_view_sale`), which the shared
detail load and the inventory presentation both consult.

### Movement kinds and which surface creates them

| Kind | Screen label | Created by |
|---|---|---|
| `sale` | Venta | Sale registration |
| `sale_modification` | Modificación de venta | Sale modification, capped by the current pending |
| `sale_cancellation` | Anulación de venta | Sale cancellation, `max(0, current pending)` |
| `sale_return` | Devolución de venta | `record_sale_return` (no screen in v1, still rendered) |
| `receipt` | Entrada física | `register_entry` (Entrada form; the sale-linked origin has no screen in v1, still rendered) |
| `loss` | Merma | Merma form |
| `correction` | Corrección | Historical only: the operation was retired by UIX-073, the rows stay rendered |
| `initial` | Conteo inicial | Activar control page |
| `count_adjustment` | Ajuste por conteo | Conteo and Conteo masivo |

A cancellation writes one positive `sale_cancellation` movement per Product
with current-generation pending, atomically with the status change (ADR 0021).
The movement is lifecycle participation, never a `receipt`: it carries the
Sale reference, requires no note and is audited by the Sale's
`SALE_CANCELLED` rows. A Product whose control is inactive, or whose deduction
belongs to a closed generation, receives no movement. "Saldo inicial" is not a
manual operation of this screen either; it only appears as the `initial`
movement of an activation or reactivation.

## Historial de existencias (`inventory.history`)

The Movimientos page filtered by one product and restricted to it: same columns,
same filters minus the product selector, plus a header naming the product and
its current balance/state when control is active. Reached from a row's
**Historial** action; it is a page, not a panel.

- *(Dated amendment 2026-11, ticket 08 of `.scratch/inventory-admin-ui`: the
  shipped surfaces are `inventory:movements` (`/inventario/movimientos/`) and
  `inventory:history` (`/inventario/<product>/historial/`), both read-only and
  gated on `inventory.view`. Movimientos renders the nine real kinds with
  their model labels (including `sale_return` and `receipt`, whose creating
  screens stay out of v1), the signed delta, the resulting balance, the Sale
  receipt number, the author's full name and the note; the note is visually
  truncated with its full text in `title` on a focusable element. Filters are
  product name/code, kind and the current-month date range with the Sales and
  Auditoría rules and wording; the bare URL is the current month and the two
  empty date keys mean the whole history. Ordering is `created_at DESC,
  seq DESC, id DESC`; Historial orders by `seq DESC` alone, because one
  Product's sequence is exact. The Sale reference links to
  `sales:admin_sale_detail` only when the viewer holds `sales.view_all`, or
  owns the Sale and holds `sales.view_own`; otherwise it is plain text, so no
  link ever lands on a 404. The shared detail route is the one whose
  `_load_sale_for_actor` gate matches that rule; the Vendor-only
  `sales:detail` would deny an Administrator holding `sales.view_all` and is
  therefore not the route this screen can link to. Empty values render `—`;
  the history header shows the Product's balance and state only while its
  control is active, and says `Sin control` otherwise. There are no totals,
  counters, row actions or edit/delete controls. Both pages pay one count
  plus one page with `select_related("product", "sale", "sale__receipt",
  "actor")`, plus the fixed shell reads.)*

## Alerts

Three surfaces, one rule, no polling.

1. **Sidebar badge** on the Inventario item: the count of products with control
   active, catalog-active, in `out_of_stock` or `low`. It is computed **only for
   viewers holding `inventory.view`** (a Vendor pays no query and sees no
   inventory navigation), and computed on **full page loads**; the module's own
   fragment writes refresh it Out-of-Band (see the BUG-074 note below). `0`
   renders no badge; the count is exposed to assistive technology with an
   accessible label ("N productos requieren atención"). **Shipped with ticket
   09 of `.scratch/inventory-admin-ui`:** `apps.inventory.services.alert_count`
   (one aggregate over `with_stock_state`) feeds the shell's
   `inventory_alert_badge` template tag; the count is part of the Inventario
   link's accessible name, and a viewer whose navigation has no Inventario
   entry - and every HTMX navigation that is not an inventory write - pays no
   stock query.
2. **Dashboard section** (see `docs/ui-specs/dashboard-admin.md`): **Agotados**,
   **Existencia baja** and the note **"N productos con control activo"**, with
   each counter linking to Existencias already filtered (the two alert cards
   carry the list's `state` filter; the total links to the unfiltered list).
   All three share the counter scope above: control active **and**
   catalog-active, so the total **excludes** commercially inactive products
   (it is the denominator of the two alert counters). A commercially inactive
   product with active control is never counted in any of the three.
   **Shipped with ticket 10 of `.scratch/inventory-admin-ui`:**
   `apps.reports.services.inventory_section` resolves the three figures in one
   grouped statement over `with_stock_state`, gated inside
   `dashboard_sections(user, period)` on `inventory.view`; the two alert
   counters are handed to the sidebar badge so the full GET does not pay a
   second inventory read.
3. **Operation message**: an inline `role="status"` region inside
   `#main-content`, filled by the response of the operation the user just
   performed ("Entrada registrada. Existencia: 12. Estado: Existencia baja."),
   dismissed automatically after three seconds (with pause on hover/focus), or
   by the user. It identifies the affected Product by name and optional code.
   It is server-rendered markup, not a
   client-side toast library, and there is no such thing as a spontaneous alert:
   without polling there is no moment in which "another product ran out" could
   be raised. When the operation ends in a redirect-after-post, the message
   survives the round-trip in a signed, five-minute token bound to the acting
   user; a crafted, tampered, expired or forwarded URL announces nothing.

**Badge refresh on the module's own writes (BUG-074).** Every successful
inventory write answered as an in-place HTMX fragment - Entrada, Merma, a
minimum change, Desactivar control, Reparar saldo - carries the refreshed
badge as an Out-of-Band swap (`#sidebar-inventory-badge`,
`hx-swap-oob="outerHTML"`). The wrapper is always rendered on the Inventario
entry so a count that falls back to zero has an element to replace, and the
link's accessible name follows the swapped sentence. Conteo and Conteo masivo
end in a full-page redirect, so their sidebar is rebuilt with the fresh count
by the ordinary full load.

**Accepted staleness, documented on purpose:** the shell navigates with
`hx-select="#main-content"`, so the sidebar is not re-rendered in-shell. Any
in-shell navigation that is not an inventory write (opening a panel, moving
between modules) can therefore show a badge one navigation behind until the
next full page load or inventory write. That is the accepted cost of "no
polling, no WebSockets, no refresh mechanism"; the Existencias page header
always shows its own freshly computed counters.

## Vendor availability (sale flow)

- The only surface is the sale flow's product list
  (`templates/sales/partials/product_list.html`): the row that offers "+ Agregar"
  shows, for controlled products, **"Disponible: N"** (integer format). At `0` it
  shows **"Agotado"**, and adding is disabled visually.
- **UIX-039 (2026-11) simplified the cart line.** The order no longer prints the
  internal stock arithmetic ("Existencia: N · Disponible para esta línea: M").
  Each line is a compact two-level card:
  - level 1: Product name on the left and the line subtotal emphasized on the
    right;
  - level 2: the `-` / quantity / `+` controls and a discreet trash control
    ("Quitar <Product>") for removal.
  - The `+` control is disabled when the line already holds the known balance.
    UIX-064 later replaced the old permanent "Máximo disponible alcanzado"
    note with a transient **"Máximo disponible: N"** warning and unified the
    typed ceiling with the catalog (see the UIX-064 amendment below).
  - UIX-064 **supersedes** the original typed-overflow allowance: the input
    clamps to the known balance in the act. If the balance moved between the
    read and the confirmation, the confirmation still rejects the sale and
    names the shortfall; the clamp is a UI ceiling, not a reservation.
- **UIX-039 also turned the catalog row into the quantity surface.** Once a
  Product is carted, its blue `+ Agregar` control becomes a compact
  `-` / quantity / `+` stepper in the same row, so the Vendor can keep selling
  from the catalog without scrolling to the order. The stepper stops at the
  known balance (or at `999` for an uncontrolled Product), and it uses the
  same per-line absolute quantity plus sequence contract as the cart controls.
  The old "✓ En carrito" text is gone: the stepper is the state.
- **How it updates:** each quantity edit posts the **absolute** quantity to
  `sales:add_item` and swaps the cart body (`hx-target="#cart"`,
  `hx-swap="innerHTML"`); removal posts to `sales:remove_item` the same way.
  The response also carries the affected catalog row as an
  `hx-swap-oob="outerHTML"` swap and the persistent bottom bar as another OOB
  swap, so the visible stepper, item count and total are always the last server
  read. There is **no client-side stock arithmetic, no optimistic decrement and
  no polling**.
- The **bottom bar** always shows the item count and running total
  (`2 productos · Ver pedido`) next to `Confirmar venta`; tapping or swiping it
  up opens the order sheet. The sheet shell lives outside `#cart`, so editing a
  quantity inside it never closes the drawer.
- Uncontrolled products show nothing: there is no number to show and none is
  invented.
- `products:list` (the Vendor's read-only catalog) shows no availability
  figure; it remains a reference list of Products.
- **Informational, never a reservation.** There is no cart hold and no soft
  commitment: the number may change after it is shown, and the definitive
  validation happens in the sale service at confirmation, which rejects the
  whole confirmation per product and names the shortfall. Client-side limits
  never replace that check, and the quantity bounds remain the domain's own
  `1..999`.
- The availability read is **centralized in the inventory domain** and consumed
  by the sales flow, returning the balances of the whole product set in one
  read. No per-product query is introduced in the listing or the cart summary.

**Shipped with ticket 11 of `.scratch/inventory-admin-ui`:**
`apps.inventory.services.available_balances` is the one read (one statement for
the whole set, empty set costs none) and returns only Products under active
control, so an uncontrolled Product is absent rather than mapped to `0`.
`apps.inventory.presentation.vendor_availability` builds a `VendorAvailability`
that owns the balance and what the line can still take, including
`max(0, balance - quantity already in the line)`. The sale flow's
`_product_rows` and `_cart_for_display` consume the read once per rendered
surface (never in the validation-only summary), `product_row.html` renders
"Disponible: N" (or "Agotado" with the tap control disabled at zero) and the
in-catalog stepper, `cart_body.html` renders the compact line and its transient
"Máximo disponible: N" note (UIX-064), and `VendorConfirmSaleView` surfaces
`InsufficientStockError` verbatim so the rejected confirmation names each
Product's missing units. `products:list` is unchanged.

**UIX-039 amendment (2026-11):** the cart line no longer renders
`Existencia`/`Disponible para esta línea`, the catalog's `+ Agregar` becomes
the stepper through the OOB row returned by `sales:add_item`/`remove_item`,
and the fixed bottom bar carries the count/total and opens the order sheet.
The server remains the only source of the figures; the sheet shell is
`templates/sales/partials/cart.html` and the swap body is
`templates/sales/partials/cart_body.html`.

**UIX-063 / BUG-063 amendment (2026-11):** both the cart line and the carted
catalog row expose the central quantity as an editable integer field
(`type="text"`, `inputmode="numeric"`, `pattern="[0-9]*"`, `maxlength="3"`).
Keydown rejects `.` `,` `+` `-` and letters; pasted text is sanitized; the
field never rewrites a valid typed value. Both surfaces clamp to the real
known balance (see the UIX-064 amendment below), and the confirmation still
names a shortfall if stock moved. A 350 ms debounce posts the absolute
quantity and the server answers a **live** edit with OOB swaps only, so the
focused field survives: a sheet edit swaps the line subtotal, the notices, the
catalog row and both summaries (the transient limit note is client-managed so
an OOB render cannot revive it); a catalog edit swaps the hidden `#cart` body
and the summaries and leaves its own row in place. Only an invalid or unavailable submission falls
back to a full cart-body swap. The OOB catalog row keeps the initial card
classes (`bg-white rounded-xl border border-gray-200 shadow-sm p-3.5`), the
`-` control carries `border border-gray-300 bg-white text-gray-700`, and
"Ver pedido" renders as a blue medium-weight action with an up chevron.

**BUG-064 / UIX-064 amendment (2026-11):** the two surfaces share one real
stock ceiling, `maxQuantity`, derived from the product balance (or `999` when
uncontrolled), never from the previous DOM value or an inherited over-stock
line. A value above the ceiling clamps in the act (158 over stock 58 becomes
58) and `+` is disabled at it; an already over-stock line still renders the
real ceiling so its next edit corrects it. The field may stay empty while it
has focus: no request and no digit restoration on `input`; `blur` normalizes
empty or zero to 1 and syncs. The note uses
`VendorAvailability.line_limit_label` ("Máximo disponible: N", "Agotado" at
zero) and is hidden immediately when the value returns below the ceiling,
both client-side and through the live OOB note. The confirmation remains the
stock authority when the balance moved after the read.

## Count draft (sessionStorage)

Purpose: survive an accidental reload mid count without inventing server state.
The individual count page is the only counting surface with this draft; Conteo
masivo deliberately keeps none (see its UIX-026/BUG-027/BUG-028 amendment).

- Keys are isolated per user and per Product:
  `inventory.count.draft.<userId>.individual:<productId>`.
- Stored content: **the typed quantity and the operation key only**
  (`{quantities: {productId: int}, operationId: uuid, savedAt: ISO }`). The
  system balance is **never** stored as if it were current; it is re-read from
  the server on every render.
- On the individual count, one compact banner carries the restore notice and
  its discard action: "Se restauró un borrador guardado en este navegador.
  Revísalo antes de guardarlo." The same banner, without the restore wording,
  says "Borrador de este conteo guardado en el navegador." when a submission
  answer keeps it. The two notices are never stacked as separate blocks above
  the form.
- The Existencias row of a Product with a local draft carries a small
  **Borrador** pill (tooltip: "Retomar conteo en borrador") that is itself the
  shortcut to that Product's count page, with an amber `hover:bg-amber-200`
  transition. The row's **Conteo** action gains an 8px amber dot while the
  draft exists, centered by the link's own `inline-flex items-center` row, so
  the pending data is associated with the action it belongs to. A page-level
  Alpine component scans only the acting user's
  `inventory.count.draft.<userId>.individual:` keys in `sessionStorage`; the
  badge and the dot are presentation only, never a server read, and they are
  rendered only for an `inventory.adjust` holder - the same permission that
  can open the count page.
- *(Dated amendment 2026-11-14, UIX-085: the draft marker becomes a direct
  link to `inventory:count` (preserving the list's query string) instead of a
  static `<span>`, and its text names the operation (**Conteo en borrador**)
  rather than the generic "Borrador". The **Conteo** action in the same row
  carries the amber dot. Both remain client-rendered from the same scanned
  `sessionStorage` keys, so a partial HTMX swap of the results region
  re-evaluates them without a server round-trip.)*
- *(Dated amendment 2026-11-14, UIX-086: the badge text returns to
  **Borrador** to keep the product cell compact; its link to
  `inventory:count`, tooltip and hover treatment stay unchanged. The
  PRODUCTO column declares `w-64 min-w-[240px]` on both its header and its
  cells, so the client-rendered pill can appear without shifting EXISTENCIA
  and the numeric columns. The pending-data marker on **Conteo** is a real
  8px circle (`inline-block h-2 w-2 rounded-full bg-amber-500 ml-1.5
  align-middle`), not a text glyph.)*
- *(Dated amendment 2026-11-14, UIX-087: the **Conteo** link becomes the
  `inline-flex items-center gap-1.5` container for its text and indicator, and
  the amber circle drops `ml-1.5`/`align-middle` to sit as a flex item. The
  8px circle is therefore centered on the text's optical axis without changing
  the `mr-3` spacing between actions.)*
- The operation key is **reused** on restore and on every retry of that same
  draft. A new draft is a new key; the same draft never mints a second one.
  Because the key is deduplicated per `(operation_id, product)`, resending a
  subset of unresolved rows under the same key is safe and cannot double-apply
  an applied row.
- Cleared **only** after a definitive response that completes the operation:
  every submitted row classified `applied` or `already_applied`. Rows returned
  `conflict` or `error` are kept in the draft for the human to resolve; applied
  rows are dropped from it.
- On a connection error or an uncertain response, the draft and its key are
  **kept**, so a retry is idempotent rather than a second movement.
- An explicit **Descartar borrador** control removes it without sending.

## Data contracts and query budgets

Ceilings to pin in tests when the screens are implemented:

- **Existencias**: a fixed number of queries independent of the row count - one
  count for pagination, one page of products with the state annotation and the
  last-movement subquery, one grouped aggregate for the chip counters, plus the
  shell's own reads. No query per row, no Python-side classification.
- **Movimientos / Historial**: one count plus one page with
  `select_related("product", "sale", "actor")`.
- **Conteo masivo**: one read for the page (product plus balance), one
  transaction per submitted product, results classified once and carried to
  the redirected GET through a one-shot session token. No browser draft and no
  extra server query.
- **Sale flow availability**: one extra read for the whole product set on the
  listing render, one for the cart summary render; never per product.
- **Badge**: at most one count per full page load, and none for a viewer without
  `inventory.view` or on an in-shell HTMX navigation (shipped with ticket 09).
  On the Dashboard (ticket 10) the badge consumes the two alert counters the
  inventory section already computed, so that page pays no badge query.
- **Dashboard**: the inventory section adds one grouped query; the section
  ceiling is 8 and the full GET was measured at **13** after ticket 10 because
  the badge shares that read. Company identity ticket 02 adds the single
  `CompanyLogo` read, so the current full GET ceiling is **14** (target
  documented in `docs/ui-specs/dashboard-admin.md`; measured at implementation,
  never lowered silently).

Reads that exist to serve the inventory screens live in `apps/inventory`; the
Dashboard section is the one exception, implemented in
`apps.reports.services` because it is part of the dashboard's own composition
point (`dashboard_sections`) and reusing the shipped `with_stock_state`
classification rather than opening a second state vocabulary.

## Audit query path (no new filter module)

- Inventory events are stored with `entity_type="products.product"`, so they are
  queried from the **Productos** module of the Auditoría screen, identified by
  their action: `STOCK_CONTROL_ACTIVATED`, `STOCK_CONTROL_DEACTIVATED`,
  `STOCK_ENTRY_REGISTERED`, `STOCK_LOSS_REGISTERED`,
  `STOCK_ADJUSTMENT_REGISTERED`, `STOCK_INTEGRITY_CHECKED` and, once
  implemented, `STOCK_MINIMUM_LEVEL_CHANGED`.
- No "Inventario" module is added to the audit filter and no `entity_type`
  mapping changes. `MODULE_ENTITY_TYPES["products"]` already contains
  `products.product`, and `AUDIT_ACTION_CHOICES` is derived from
  `AuditLog.Action.choices`, so the new action appears in the filter without a
  forms change.

## Permissions

| Surface | Requirement |
|---|---|
| Inventario pages (Existencias, Movimientos, Historial) | `inventory.view` |
| Dashboard inventory section | `inventory.view` |
| Sidebar badge and entry | `inventory.view` |
| Entrada, Merma, Conteo, Conteo masivo, Reparar saldo | `inventory.adjust` |
| Configurar mínimo, Activar control, Desactivar control | `inventory.configure` |
| Verificar integridad | `inventory.view` (service contract) |
| Vendor availability in the sale flow | no inventory permission (rides the sale flow) |

*(Dated amendment 2026-11, tickets 02-03 of `.scratch/inventory-admin-ui`: the
row-expansion endpoints require `inventory.view` **as well as** their operation
codename, because they re-render the Existencias results region they live in -
an adjust-only viewer would otherwise read the list's balances through an
operation URL. The seeded Administrator holds both; the extra gate is
defence-in-depth, not a second catalog vocabulary.)*

Gating uses `require_catalog_permission` / `require_any_catalog_permission`
after `login_required`; no `permission_required` with auto-permission codenames,
no group-name checks, no new codename. The admin catalog is Administrator-only
in the seeded Groups, so in practice these are Administrator screens; the
Interfaces never assume a role, only effective permissions.

## Microcopy

| Concept | Text |
|---|---|
| Sidebar entry | **Inventario** |
| Page titles | **Existencias**, **Movimientos**, **Conteo**, **Conteo masivo**, **Activar control**, **Historial de existencias** |
| States | **Agotado**, **Existencia baja**, **Normal**, **Sin control** |
| Resulting preview | **Existencia: N → M und.** + semantic state pill (UIX-075) |
| Quantity fields | **Cantidad a ingresar** / **Cantidad a descontar** / **Cantidad física contada** |
| Quantity help | "Se suman a la existencia actual." / "Se descuentan de la existencia actual." / "Reemplaza la existencia registrada." |
| Product chip | **Producto inactivo** |
| Balance noun | **Existencia** (never "stock" on screen) |
| Actions | **Entrada**, **Merma**, **Conteo**, **Conteo masivo**, **Configurar**, **Activar control**, **Desactivar control**, **Verificar integridad**, **Reparar saldo** |
| Count balance | **Existencia actual registrada: N unidades** / "Saldo al abrir esta pantalla; el conteo que registres lo reemplazará." |
| Count result | "Conteo registrado con éxito. Nueva existencia: N (Anterior: M \| Ajuste: ±K unidades)." / "Sin ajuste." |
| Minimum field | **Mínimo**, help: "Si la existencia es igual o menor que este valor, el producto se marca como existencia baja. Un mínimo de 0 desactiva el aviso." |
| Minimum validation | "Ingresa un número entero igual o mayor a 0." (red, replaces the help while invalid) |
| Empty values | `—` |
| Empty list | "Todavía no hay productos registrados." / "No hay productos que coincidan con el filtro." |
| Empty history | "Este producto no tiene movimientos." |
| Uncontrolled row | "Sin control activo: actívelo primero." |
| Restored draft | "Se restauró un borrador guardado en este navegador. Revísalo antes de guardarlo." |
| Kept draft | "Borrador de este conteo guardado en el navegador." |
| Draft saved while typing | **Borrador guardado · Descartar** (form card header) |
| Draft badge | **Borrador** (link to the count page, tooltip "Retomar conteo en borrador") |
| Draft action dot | 8px amber circle, vertically centered in the **Conteo** link, while a draft exists |
| Count note | **Nota (opcional)**, placeholder "Motivo o detalle del conteo", 500 characters |
| Batch summary | **Aplicados**, **Ya aplicados**, **Conflictos**, **Errores** |
| Batch result badges | **Aplicado**, **Ya aplicado**, **Conflicto**, **Error** |
| Negative count error | **Error** badge + "Debe ser mayor o igual a 0." (full sentence in the tooltip) |
| Post-count actions | **Volver a Existencias** (primary) / **Registrar otro conteo** |
| No-op minimum | "El mínimo no cambió." |
| Incident verdict | "El libro no cuadra consigo mismo. No se repara automáticamente; requiere revisión técnica." |

## Domain dependencies

**Blocking (approved).** These must land before or with the
screens; the screens never emulate them. Status per item: 1-2 shipped with
ticket 02 of `.scratch/inventory-admin-ui`, 3 with ticket 01, the rest with
the remaining tickets.

1. **Minimum per product (PRD FR-043 / BR-034, dated amendment 2026-11).**
   **Shipped with ticket 02 of `.scratch/inventory-admin-ui`.**
   `StockLevel.min_level` existed but no rule read it. It needs:
   - `set_minimum_level(product, *, min_level: int, actor: User | None = None) -> MinimumLevelResult`
     gated by `inventory.configure`, whole `>= 0`, `select_for_update` on the
     row, refusing with `StockControlInactiveError` when there is no active
     control (a `StockLevel` row is never created just to hold a minimum), and
     an idempotent no-op when the value does not change - reported as
     `MinimumLevelResult.changed`, decided under that lock, so a caller never
     re-derives the no-op outside the transaction that owns it.
   - `InvalidMinimumLevelError` in `apps/inventory/exceptions.py` for invalid
     values (not `InvalidStockCountError`, which would speak of a count).
   - Deactivation keeps the value; reactivation reuses the frozen row and
     therefore the value.
2. **Minimum audit action (approved 2026-11).**
   **Shipped with ticket 02 (the catalog's 30th action).**
   `STOCK_MINIMUM_LEVEL_CHANGED` = `"Mínimo de existencias cambiado"`, with
   `entity_type="products.product"`, `entity_id=product.id`,
   `field="stock_min_level"` (new module constant `STOCK_MINIMUM_FIELD`), and the
   old/new integers, emitted in the same `transaction.atomic()` as the update
   and only on a real change. Consequences: `apps/audit/models.py` (the catalog
   becomes 30 actions), one `AlterField` migration on `action` (no-op at the
   database), the catalog-drift test (`apps/audit/tests/test_models.py`), the
   audit spec list in `docs/spec-mvp.md` and PRD section 15, and the stale
   "23 real actions" docstring in `apps/audit/forms.py` (corrected to the
   catalog's 30 with ticket 02; 23 had already been stale at 29).
   `PRODUCT_UPDATED` and `STOCK_ADJUSTMENT_REGISTERED` are deliberately not
   reused.
3. **Centralized stock-state predicate.** **Shipped with ticket 01.**
   `StockState` (`uncontrolled`,
   `out_of_stock`, `low`, `normal`), the pure `stock_state(...)` predicate with
   an explicit control flag, and the `with_stock_state(queryset)` ORM annotation
   with a parity test.
4. **Centralized availability read for the sale flow.** **Shipped with ticket
   11.** `apps.inventory.services.available_balances` returns the balances of a
   set of Products in one read, consumed by `sales` for the listing and the
   cart summary. No per-product queries, no client-side state.
5. **Dashboard section.** **Shipped with ticket 10.**
   `apps.reports.services.inventory_section` is gated by `inventory.view`
   inside `dashboard_sections(user, period)` and resolves the three figures in
   one grouped statement; the section ceiling is 8 and the full GET stayed at
   the measured 13 because the badge consumes the section's alert counters.
   Company identity ticket 02 adds the single `CompanyLogo` read, so the
   current full GET ceiling is 14 (see `docs/ui-specs/dashboard-admin.md`).
6. **Badge read.** **Shipped with ticket 09.** An `inventory` read returning the
   alert count, consumed by a template tag in `apps/inventory/templatetags/`
   (the first template tag in the project that reads the database; `money` and
   `trend` only format).
7. **The screens themselves**: URLconf, views, forms, templates and fragments in
   `apps/inventory`. **Shipped so far:** Existencias (`inventory:stocks`), the
   Configurar minimum expansion (`inventory:configure`), the Entrada and Merma
   expansions (`inventory:entry`, `inventory:loss`; UIX-073 retired the
   redundant Corrección endpoint), the individual count page (`inventory:count`)
   with its per-user draft contract, the Conteo masivo shelf walk
   (`inventory:batch_count`) with its Post/Redirect/Get result handoff, the
   control lifecycle (`inventory:activate` and `inventory:deactivate`), the
   per-product integrity verdict (`inventory:integrity`) with its audited
   repair (`inventory:repair`), and the read-only ledger
   (`inventory:movements` and `inventory:history`). The sidebar alert badge
   shipped with ticket 09, the dashboard Existencias section with ticket 10,
   and Vendor availability in the sale flow with ticket 11. This is a new
   surface, not an Admin-to-shell migration.

**Already backed by shipped domain code (buildable as soon as the screens are
authorized):** activation with an initial count and deactivation; entries with a
mandatory origin; losses; signed corrections; batch counting with the four
BR-032 categories and per-product idempotency; the movement ledger with
`balance_after`, `seq`, `actor`, `note` and the optional `sale` reference; the
consistency check and the explicit repair with its incident refusal; the **seven
inventory-specific actions shipped** (`STOCK_CONTROL_ACTIVATED`,
`STOCK_CONTROL_DEACTIVATED`, `STOCK_ENTRY_REGISTERED`, `STOCK_LOSS_REGISTERED`,
`STOCK_ADJUSTMENT_REGISTERED`, `STOCK_INTEGRITY_CHECKED`,
`STOCK_MINIMUM_LEVEL_CHANGED`); the nine movement kinds with their Spanish
labels.

**Explicitly not buildable from this spec:** the return screens (both doors), any
form that creates `sale_return` or a sale-linked `receipt`.

## Test seams (to implement with the screens)

- **S1 - state definition**: pure predicate (including `min_level == 0`,
  `quantity == 0`, and uncontrolled) and SQL parity with `with_stock_state`;
  counter scope excludes uncontrolled and commercially inactive products.
- **S2 - Existencias**: ordering, chips and their counters under a search,
  empty states, `Último movimiento` from the ledger with no per-row query,
  `Sin control` rendering with an empty balance (not `0`), inactive chip,
  action visibility per effective permission on both row and expansion, and
  the UIX-085 clickable **Borrador** shortcut (with the filtered list state)
  plus the 8px amber dot centered in the row's **Conteo** action, and the
  UIX-086 reserved PRODUCTO column width.
- **S3 - expansion operations**: entry/loss field contracts,
  success re-render, inline domain error with no write, preserved filters and
  page, the non-HTMX PRG fallback, the deactivation confirmation through the
  shared dialog, the semantic resulting-state pill, the UIX-075 concise
  quantity labels, single help/error slot, native red invalid input, semantic
  UIX-082 focus rings and space-reserving right-aligned projection, the
  contrasting UIX-077 active action pill and white projection capsule with its
  UIX-079 desktop gap, and the UIX-073 retirement
  of Corrección (no trigger, no route, no filter option; historical rows still
  rendered).
- **S4 - counting**: individual count result reported against the server's
  balance, the shared UIX-075 quantity block and its live
  resulting-existence/state preview, zero delta kept, BR-032
  `conflict` meaning only, the UIX-083 administrative grid, top return link,
  product-summary grid, optional note field (500-character counter and
  ledger storage) and the split draft presentation (restored/kept banner
  versus in-form live-save indicator), and its draft
  restore/key reuse/clearing rules. Batch counting: disabled rows for
  uncontrolled products, four categories as coloured badges, a repeated
  product refused, the coloured summary counters, a successful POST answering
  `302` with a one-shot session-bound result token, a refresh rendering a clean
  GET with no second movement, no browser draft on the page, applied and
  already-applied fields cleared and editable, conflict/error values kept, a
  fixed four-column table, the compact negative-count error with its full
  tooltip, the red invalid input, and the preventive `min`/`step`/keydown
  attributes.
- **S5 - activation**: new generation explained, `initial` bridging on
  reactivation, already-active state instead of a crash.
- **S6 - minimum**: audit row on a real change, no audit and no write on a
  no-op, refusal without active control, value preserved across
  deactivation/reactivation, `inventory.configure` enforcement, and the
  BUG-081 integer-only guard (empty/negative/fractional disables Guardar and
  turns the single feedback slot red while the help stays gray).
- **S7 - integrity**: verdict rendering for the four classes, verify available
  with `inventory.view`, repair only for `inventory.adjust` and only on
  `balance_divergence`, incidents with no action.
- **S8 - Movimientos**: filters and date rules, read-only, kind labels, the
  deterministic order (`created_at DESC, seq DESC, id DESC`; no ties across a
  page boundary), single-product history ordered by `seq DESC`, and the
  sale reference link rule (`sales.view_all`, or own Sale plus `sales.view_own`,
  plain text otherwise, never a link that 404s).
- **S9 - alerts**: badge only with `inventory.view`, computed on full loads and
  refreshed as an Out-of-Band swap by the module's own fragment writes
  (BUG-074), dashboard counters linking to filtered Existencias with the total
  counting only controlled catalog-active products, operation message as the
  only toast, and no polling/refresh code.
- **S10 - Vendor availability**: **shipped with ticket 11.** Shown for
  controlled products only, `Agotado` at zero, the cart line summary
  distinguishing physical balance from
  `max(0, existencia - cantidad en el carrito)` and refreshing on each server
  render, absence in `products:list`, one read for the whole set (no N+1), and
  the confirmation still rejecting a shortfall server-side.
