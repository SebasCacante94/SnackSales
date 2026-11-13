# 0006 — Application Shell (Sidebar + HTMX Navigation)

Define a persistent application shell (`base.html`) containing a sidebar, header, and `#main-content` area. All authenticated pages extend this shell. HTMX navigates within the shell by replacing only `#main-content`, keeping the sidebar and header in the DOM.

The shell gives SnackSales the feel of a complete management application rather than a set of independent pages. The sidebar provides persistent orientation and navigation for both Administrators (grouped by category) and Vendors (flat list), driven entirely by effective catalog permissions. The header shows the current section title and user identity on desktop; on mobile it collapses to a hamburger that opens the sidebar as a drawer.

**Navigation mechanism:** `hx-boost="true"` on the `<body>` with `hx-select="#main-content"`. Every view returns a full page. HTMX intercepts link clicks, downloads the full page, extracts the `<main id="main-content">` element, and swaps it into the DOM. The URL updates and browser Back/Forward work correctly. Progressive enhancement is preserved: without JavaScript, full-page navigation works as usual. Django Admin pages trigger full navigation (out of the shell). A "Volver a SnackSales" link in the Admin header once returned the user to their role-appropriate home via `accounts:dashboard`; ADR 0014 superseded that: the Admin is superuser-only and its chrome no longer links into the business shell, since the superuser is denied every business route.

**HTMX shell boundary:** any link whose target is a standalone page - no `#main-content` - must disable boost on that element (`hx-boost="false"`): the logout form (which redirects to the standalone `/login/`), every `admin:*` link (Django Admin page), and the Administrator's printable receipt (`sales:admin_sale_receipt`). Otherwise HTMX would intercept the navigation and swap an empty fragment after the redirect, leaving a blank screen. The Vendor's receipt (`sales:receipt`) is rendered inside the shell and therefore keeps boosted navigation (BUG-045). Links out of the shell are the exception, not the rule.

**Title synchronization:** Each page's `<main>` element carries a `data-page-title` attribute derived from the `NavItem.label` (or contextual text for secondary pages). After each HTMX swap, Alpine.js reads `data-page-title` from the new content and updates the `#page-title` element in the header. This keeps the visual title in sync without modifying the document title via OOB swaps.

**Sidebar behavior:**
- Desktop (>= 1024px): inline sidebar, 250px expanded / 72px collapsed. Toggle button at the bottom. State persisted in `localStorage`.
- Mobile/tablet (< 1024px): drawer overlay, 280px width. State managed by Alpine.js (`mobileDrawerOpen`). Independent from desktop collapsed/expanded state. Drawer closes immediately on item selection.
- Active item: left border accent + text/icon in accent color.
- Collapsed state: centered icons only, no category labels, native tooltip/aria-label for identification.
- Logout: form POST at the bottom of the sidebar, visually separated from navigation items. Icon + text when expanded; icon only when collapsed.

**Data model:** `NavItem` carries `codename`, `label`, `url_name`, `icon` (Heroicons SVG reference), and `category` (nullable, for Admin grouping). `SidebarGroup` carries `label: str | None` and `items: tuple[NavItem, ...]`. The sidebar receives `tuple[SidebarGroup, ...]` from `sidebar_groups_for()` — pre-filtered by effective permissions and pre-grouped by category. (`nav_items_for()` is the flat, ungrouped counterpart used for the Vendor workspace actions and Administrator module grid cards.) The sidebar template renders this structure without template-level permission logic.

**Component responsibilities:**
- Tailwind CSS: styles
- Flowbite: visual base / markup reference for sidebar pattern (no JavaScript)
- Alpine.js: sidebar state (expand/collapse, drawer open/close, title sync, loading indicator)
- HTMX: partial navigation
- Django: rendering, authorization, source of truth for navigation and permissions

Considered options: full page reload for every navigation (slow, loses shell state), turbolinks (deprecated, similar to HTMX but less maintained), React/Vue SPA (disproportionate complexity for a Django monolith), `hx-boost` with `hx-target` on individual links (requires marking every link; `hx-select` is declarative and automatic). The `hx-boost` + `hx-select` approach required the fewest changes to existing views (none — they already return full pages) and preserved progressive enhancement.

Consequences: all pages must extend `base.html` (login and password reset are standalone, outside the shell). The sidebar refreshes only on full page reload, not on HTMX navigation — this is acceptable because the sidebar never controls access (backend always validates). Django Admin remains a separate system with its own shell; the transition between SnackSales and Admin is an intentional full-navigation seam. The `NavItem` dataclass gains `icon` and `category` fields; the existing `OPERATIONAL_NAV` and `ADMIN_MODULE_NAV` tuples are updated accordingly. HTMX moves from per-page CDN loading to a single load in `base.html`.
