# 0019 - Company Identity Is Current Configuration, Not Frozen Sale Data

The Receipt is the business's single source of truth for sales, and ADR 0010
made it a historical document by freezing the Client, Vendor and Product data
it displays. The company that issues the receipt has no frozen representation:
the visible name is provisional and the business now has a real commercial name
(`Snacho's`) and wants an optional logo. Treating that identity as sale data
would require a snapshot column on every Sale and a backfill, and would freeze a
brand asset that is not transaction data.

**Decision:**

- **Company identity is global deployment/runtime configuration, not Sale
  data.** It consists of the commercial company name and an optional company
  logo. It is not per user, per branch or per Sale.
- **The commercial name is deployment configuration.** `COMPANY_NAME` defaults
  to `Snacksales`; the production deployment sets `COMPANY_NAME=Snacho's`.
  `SnackSales` remains the technical project name and is not the visible
  commercial identity.
- **The logo is a runtime-managed singleton.** A single `CompanyLogo` row,
  with one shape and one logo at a time, is written only through the company
  service by an actor holding `company.manage_logo`. The logo is stored as a
  definitive square crop plus server-generated display sizes. There is no
  second admin path.
- **Receipts render the current company identity**, including historical Sales.
  No `Sale` column copies the name or logo, and no per-Sale snapshot is taken.
- **ADR 0010 is not amended.** It continues to govern the frozen Client, Vendor
  and Product data. The issuer identity was outside its scope and is decided
  separately here.
- **The history of the logo asset is the audit trail.** Logo replacements,
  shape changes and removals are audited as `COMPANY_LOGO_UPDATED` with
  field-level rows. A name change is a deployment operation and is not audited.
- **The logo is served by a versioned public view.** The versioned display and
  small files are readable without a session because the login page shows them;
  the master is permission-gated. Stored versions are retained for the logo
  retention window, and the cache lifetime announced for a version never
  exceeds its remaining retention.

Considered options:

- **Snapshot the issuer identity per Sale.** Rejected: it adds columns and a
  backfill to every Sale, freezes a brand asset that has no accounting meaning,
  and makes a logo replacement rewrite the identity of future documents only by
  copying it again. The receipt is internal and has no fiscal validity, so
  current branding is the intended behaviour.
- **Keep the logo as a static file in the repository.** Rejected: it cannot be
  changed from the interface, which is the requested capability.
- **Move the name into the database and expose a name editor now.** Deferred:
  it is not approved for the MVP. The `company_identity()` composition point
  and the singleton model leave room for that evolution without changing the
  templates.
- **Apply the logo shape only with CSS.** Rejected: the stored/served asset
  would be inconsistent across print and any future document rendering, and
  the fallback shape would not be part of the asset contract.

Consequences:

- An already-issued Receipt can show a newer company name or logo. That is
  deliberate: the issuer identity is current configuration, while the Sale's
  Client, Vendor and Product snapshots remain frozen per ADR 0010.
- If the business ever needs the issuer identity as of the Sale, that is a new
  domain decision with new frozen fields, not a retrofit of this ADR.
- The media volume is part of the deployment's persistent state and must be
  included in backups. Old logo versions are retained for cache correctness,
  not as a visible history feature.
- The company name is configured and changed by deployment, not through the
  application; changing it requires a restart or container recreation.

**Implementation status (2026-11-16, ticket 08):** the singleton
(`CompanyLogo`), the version metadata (`CompanyLogoVersion`), the
`company.manage_logo` catalog entry, the one write path
(`set_company_logo`), the versioned public display/small view, the protected
master, the retention-bounded cache, the `COMPANY_LOGO_UPDATED` audit rows,
the full Empresa page with its local Cropper raster editor, shape editing,
removal, the shared receipt identity header (the current display logo at
24 mm print / 64 px screen, the name, number and date in one right-hand
block, and the name alone without a logo), the 395-day prune triggered after a
successful save or removal, the manual orphan-cleanup command, the
browser-only SVG structural inspection/serialization/rasterization path, and
the "Empresa" module of the Auditoría query (the identity resolved as
"Identidad de la empresa", its link gated by `company.manage_logo`, and logo
changes stated as "Logo actualizado" / "Logo eliminado" without version
tokens, paths or file names) are implemented. This note records progress and
does not amend any decision above.

**Dated extension (2026-11-23, Site icon):** the Company identity now also
derives a **Site icon** from the stored square master: a 32x32 PNG, a
16/32/48 ICO and a 180x180 Apple Touch icon. The favicon is generated by the
same logo write path, stored under the version token with real file names,
backfilled for existing logos, served through versioned public URLs for normal
pages and a stable public route for error pages and `/favicon.ico`, and falls
back to a generated monogram of the Company name and then to static assets.
The logo remains the only editable identity asset; the site icon is not a
second logo, a second write path or a per-Sale snapshot. The stable route and
the versioned route use the SHA-256 ETag and the version's remaining retention
as decided in ADR 0022. The existing logo, shape, audit and retention
decisions in this ADR are unchanged.
