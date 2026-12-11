#!/usr/bin/env bash
# Build the compiled Tailwind stylesheet for local development.
#
# Production always compiles the sheet in the Docker `tailwind` build stage.
# This script exists for a developer running `manage.py runserver` outside
# Docker, where the compiled file has to exist under static/css/.
set -euo pipefail

VERSION="${TAILWIND_VERSION:-3.4.17}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CACHE="${TMPDIR:-/tmp}/snacksales-tailwind"
BIN="${CACHE}/tailwindcss-linux-x64-${VERSION}"

mkdir -p "${CACHE}" "${ROOT}/static/css"
if [ ! -x "${BIN}" ]; then
  echo "Downloading Tailwind CLI ${VERSION} ..."
  curl -fsSL -o "${BIN}" \
    "https://github.com/tailwindlabs/tailwindcss/releases/download/v${VERSION}/tailwindcss-linux-x64"
  chmod +x "${BIN}"
fi

cd "${ROOT}"
"${BIN}" -c tailwind.config.js -i tailwind/input.css -o static/css/tailwind.css --minify
echo "Wrote ${ROOT}/static/css/tailwind.css"
