# Cropper.js 2.3.1 (vendored)

- Source package: `cropperjs@2.3.1` from npm.
- Bundle: `dist/cropper.min.js` (UMD, compressed).
- Source URL: `https://unpkg.com/cropperjs@2.3.1/dist/cropper.min.js`
- License: MIT, Copyright 2015-present Chen Fengyuan. See `LICENSE`.
- SHA-256, recorded in `SHA256SUMS`.

The bundle is committed because the project must not depend on a CDN, a Node
toolchain or a JavaScript package manager (ADR 0019). It is loaded only by the
Empresa page (`/empresa/`). To upgrade, replace the file, refresh `LICENSE` and
`SHA256SUMS`, and re-verify the page contract in
`docs/ui-specs/company-identity.md` section 8.3.
