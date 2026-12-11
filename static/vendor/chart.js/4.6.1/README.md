# Chart.js 4.6.1 (vendored)

- Source package: `chart.js@4.6.1` from npm.
- Bundle: `dist/chart.umd.min.js` (UMD, compressed).
- Source map: `dist/chart.umd.min.js.map` (referenced by the bundle's
  `sourceMappingURL` trailer).
- Source URLs:
  - `https://unpkg.com/chart.js@4.6.1/dist/chart.umd.min.js`
  - `https://unpkg.com/chart.js@4.6.1/dist/chart.umd.min.js.map`
- License: MIT, Copyright 2014-2024 Chart.js Contributors. See `LICENSE`.
- SHA-256 of both files, recorded in `SHA256SUMS`.

The bundle is committed because the project must not depend on a CDN, a Node
toolchain or a JavaScript package manager (ADR 0020). It is loaded only by the
Administrator dashboard's daily trend, through `SnacksalesCharts.load()` in
`static/js/charts.js`; the shell never declares it and no Vendor screen ships
its path.

The source map is vendored because the bundle declares it and Django's
`CompressedManifestStaticFilesStorage` post-processes that reference: without
the file, `collectstatic` aborts the production image build. Keeping the map
also lets browser devtools map the minified bundle when needed. Neither file
is loaded by a normal page.

To upgrade, replace `chart.umd.min.js` and `chart.umd.min.js.map`, refresh
`LICENSE` and `SHA256SUMS`, re-verify the trend contract in
`docs/ui-specs/dashboard-admin.md` and the browser acceptance checklist for the
version change, and confirm `Chart.getChart(canvas)` still returns the instance
bound to a canvas (the only API the cleanup helper relies on).
