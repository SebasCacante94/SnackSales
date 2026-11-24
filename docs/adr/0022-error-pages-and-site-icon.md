# 0022 - Error Pages, Site Icon and HTMX Authentication Contracts

The Application Shell has no custom error surfaces. With `DEBUG=False`, Django
answers 400/403/404/500 with its default English page, and with CSRF failures
with a technical page. Those default 400/403/404 handlers render with
`request`, which runs the global company context processor and reads the
`CompanyLogo` singleton: an error page can fail because the database is down.
The same absence of a server contract makes HTMX fragile: a session-expired
request follows the 302 to the standalone login page, whose missing
`#main-content` either removes the shell content (boosted navigation) or is
inserted into a fragment (`hx-select="unset"`). The root URL `/` is not routed,
and several protected views redirect to `/accounts/login/`, a path that does not
exist because `LOGIN_URL` was never configured.

The company identity also stops at the page. The logo is visible in the shell,
login and receipt, but the browser tab has no icon, and the business wants the
configured logo to be the favicon without a second upload or a second visual
identity.

**Decision:**

- **The Site icon is a derived part of the Company identity, not a second
  logo.** It is generated from the stored 1024 square master in three variants:
  a 32x32 PNG with the current shape and transparency, an ICO with 16/32/48
  frames shaped at each size, and a 180x180 Apple Touch icon using the unshaped
  master centered at 80% over an opaque white background. There is no 192/512,
  no manifest and no `mask-icon`.
- **The site icon is written by the logo's existing write path.** The singleton
  and the version row keep the real storage names of the three variants. The
  public versioned route serves a stored variant or 404, never a fallback; a
  stable public route serves the current variant for error pages and
  `/favicon.ico`. The fallback is a generated monogram of the company initial,
  and then a static asset per variant. None of the fallbacks needs the ORM.
- **Cache is honest and ETags are content-based.** Versioned URLs advertise
  only the version's remaining retention (minus the 60-second safety margin),
  never a fresh 395 days. The stable route and `/favicon.ico` use `no-cache`
  plus a SHA-256 ETag over the exact bytes and the representation state
  (`logo`, `monogram`, `fallback`); a 304 is returned only when the current
  representation is identical. Fallback responses caused by a database,
  storage or generation error use `no-store`.
- **Existing logos are backfilled without a version bump.** A maintenance
  command reads the current master and shape, writes the three variants under
  the current token with deterministic content-addressed names (full SHA-256),
  and updates the three names in the singleton and version row in one
  transaction. It preserves `version`, `created_at` and `updated_at` and writes
  no audit row. Before writing, it checks all three names: a name that exists
  with different bytes is an integrity error, never overwritten and never
  replaced by a generated alternative. A database failure after writing leaves
  the old identity intact; the next run reuses the same deterministic files.
- **400, 403, 404 and 500 get custom handlers and standalone templates.** The
  handlers render with `render_to_string` and a plain context, without
  `request`, so the global context processor does not run. The static identity
  reads `COMPANY_NAME` and computes the initial in a leaf module; a full
  `company_identity()` still composes the logo for normal pages. The pages are
  in Spanish, have one `h1`, one "Ir al inicio" action to `/`, use no shell,
  Tailwind, Alpine, HTMX or CDN, and never expose a path, exception, identifier
  or CSRF reason.
- **The 500 page is independent of the database.** It has a minimal inline HTML
  fallback if its own template or URL resolution fails. Django continues to log
  the original exception.
- **The 403/404 policy is unchanged.** A 404 page is neutral for any 404 the
  flow decided; a 403 stays a 403 and only uses the custom page when the flow
  uses Django's `PermissionDenied` mechanism. Existing plain-text
  `HttpResponseForbidden` responses are not normalized in this decision.
- **405 keeps the framework response.** No custom handler, template or
  middleware is introduced for it.
- **CSRF has its own failure view.** It returns the 403 layout with a
  session/form-expired message, no `reason`; HTMX requests also carry
  `X-CSRF-Failed: 1`.
- **`/` routes to `accounts:dashboard`.** A non-permanent redirect reuses the
  existing login dispatch and role gate; the superuser boundary still sees a
  resolved route and sends the technical superuser to `/admin/`.
- **`LOGIN_URL` is `accounts:login`.** The setting is the single correction for
  the protected views that used the default `/accounts/login/` path. The
  existing native `login_required` redirects remain the native contract.
- **HTMX session expiry is a server contract.** A middleware returns
  `200 + HX-Redirect` to the login for an unauthenticated HTMX request to a
  non-exempt view. The exemptions are the six authentication endpoints by view
  name, the `admin` namespace, the public identity/site-icon routes, static
  assets and the media prefix in `DEBUG`. Native requests are untouched. This
  fixes both the blanked `#main-content` and the inserted login fragment.
- **The global HTMX layer is a last resort.** A page-level GET with a 4xx/5xx
  response navigates to the response URL so the browser renders the standalone
  error page; a fragment 4xx is left alone; a fragment 5xx or a network error
  shows one non-blocking notice; a CSRF marker triggers a full reload. The
  layer never changes `htmx.config.responseHandling`, never converts every 4xx
  into a modal, and never replaces a flow's validation contract. "Recargar"
  executes `window.location.reload()` and never repeats a POST. The existing
  loading bar hides on `htmx:afterRequest` for success, HTTP errors, aborts and
  timeouts; no second bar is added.
- **The scope excludes media serving, proxy pages and the pre-existing flow
  gaps.** The product-photo media view, 502/503/504/413 proxy pages, silent 4xx
  responses, `StockContentionError` handling and the terminal fetch timeout are
  documented as independent work. In particular, no `MEDIA_ROOT`, `STORAGES`,
  Docker or permission changes are part of this decision.

Considered options:

- **Only add 400/403/404/500 templates without custom handlers.** Rejected:
  Django's 400/403/404 handlers pass `request` and would still query the
  company identity, so a database outage could break the error page.
- **Use `company_identity()` in the error pages.** Rejected: it is the ORM read
  the capability exists to avoid.
- **One global HTMX modal for every error.** Rejected: it would override
  validation/domain contracts, the company identity's "403 no swap" rule and
  the flows that intentionally return 200 feedback fragments.
- **Convert all business 403 responses to the custom page.** Deferred: it is a
  representation-only change outside this decision; the existing direct
  responses stay untouched.
- **Add a 405 page through a response-rewriting middleware.** Rejected: a
  technical case does not justify another global layer.
- **Reuse the 128px `small` logo as the favicon.** Rejected: it has no Apple
  Touch variant, its circular mask loses area at 16/32px, and transparency can
  disappear on dark browser chrome.
- **Generate the favicon on every page request.** Rejected: it would couple the
  favicon to the request path and the database; generation belongs to the
  existing logo write path, with a backfill for existing logos.
- **Serve media through WhiteNoise.** Rejected: WhiteNoise indexes static
  assets at startup and is not a runtime upload service.

Consequences:

- `apps/company` gains three site-icon fields on the singleton and the version
  row, image generation, two public view families, the stable ETag/fallback
  path and the backfill command; the existing prune and orphan verification
  must know the six names.
- The URLconf gains the root redirect and the error handlers; `accounts` gains
  the HTMX login middleware; `settings` gains `LOGIN_URL`; the shell gains the
  site-icon links and the minimal HTMX error notice.
- The new tests must prove zero-query error rendering, the site-icon cache and
  ETag contract, the backfill collision/retry behavior, the root dispatch and
  the HTMX exemptions. Browser-only behavior is covered by a manual checklist;
  no Playwright/Selenium harness is added.
- Documentation is consolidated in `docs/ui-specs/error-pages.md`,
  `docs/ui-specs/company-identity.md` and the implementation spec
  `.scratch/site-icon-and-error-pages/spec.md`. ADR 0019 remains the authority
  for the identity and its dated extension records the site icon.
- The known gaps stay visible: product media is not served in production, the
  proxy error pages do not exist, and the Group 3 flow gaps still need their own
  analysis.

**Depends on:** ADR 0006 (Application Shell and its `hx-select` navigation);
ADR 0014 (technical-superuser boundary and login dispatch); ADR 0019 (Company
identity, logo singleton, versioned cache and retention); ADR 0002 (audit
discipline); ADR 0017 (HTMX confirmation/recovery contracts that must not be
replaced by the global layer).

**Provenance:** approved by the business owner in the 2026-11-23 interview and
documented in `.scratch/site-icon-and-error-pages/spec.md`. The functional copy,
states and acceptance matrix are in `docs/ui-specs/error-pages.md`; the site
icon extension is in `docs/ui-specs/company-identity.md`. Media serving, proxy
pages and the Group 3 findings are explicitly out of this decision.
