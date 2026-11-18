# Chart.js 4.6.1 (vendored)

- Source package: `chart.js@4.6.1` from npm.
- Bundle: `dist/chart.umd.min.js` (UMD, compressed).
- Source URL: `https://unpkg.com/chart.js@4.6.1/dist/chart.umd.min.js`
- License: MIT, Copyright 2014-2024 Chart.js Contributors. See `LICENSE`.
- SHA-256, recorded in `SHA256SUMS`.

The bundle is committed because the project must not depend on a CDN, a Node
toolchain or a JavaScript package manager (ADR 0020). It is loaded only by the
Administrator dashboard's daily trend, through `SnacksalesCharts.load()` in
`static/js/charts.js`; the shell never declares it and no Vendor screen ships
its path.

To upgrade, replace `chart.umd.min.js`, refresh `LICENSE` and `SHA256SUMS`,
re-verify the trend contract in `docs/ui-specs/dashboard-admin.md` and the
browser acceptance checklist for the version change, and confirm
`Chart.getChart(canvas)` still returns the instance bound to a canvas (the only
API the cleanup helper relies on).
