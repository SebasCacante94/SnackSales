# Site icon static fallbacks (ADR 0022)

Last-resort assets served by `company:site_icon_current` when the database,
the Company logo storage or the monogram renderer fails. They are static
bytes: serving them never calls Pillow, the ORM or the logo storage, so they
survive the outage that produced the fallback.

| File | Content |
|---|---|
| `fallback-32.png` | 32x32 RGBA PNG, transparent outside the `#2563eb` circle |
| `fallback.ico` | ICO with 16, 32 and 48 frames, each masked at its own size |
| `fallback-180.png` | 180x180 opaque PNG, white outside the `#2563eb` disc |

The mark is deliberately neutral (a white dot, not the company initial): the
initial comes from `COMPANY_NAME` and is rendered by the monogram, which is the
normal no-logo representation. These files are the static degradation of that
monogram, based on the same blue/white palette and circular shape.

If one is missing, the stable route answers `404 no-store`; it never blocks the
error page that links it.
