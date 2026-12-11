# Build the compiled Tailwind stylesheet for local development.
#
# Production always compiles the sheet in the Docker `tailwind` build stage.
# This script exists for a developer running `manage.py runserver` outside
# Docker, where the compiled file has to exist under static/css/.
param(
    [string]$Version = $(if ($env:TAILWIND_VERSION) { $env:TAILWIND_VERSION } else { "3.4.17" })
)

$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$cache = Join-Path ([System.IO.Path]::GetTempPath()) "snacksales-tailwind"
$binary = Join-Path $cache "tailwindcss-windows-x64-$Version.exe"

New-Item -ItemType Directory -Force -Path $cache | Out-Null
if (-not (Test-Path $binary)) {
    $url = "https://github.com/tailwindlabs/tailwindcss/releases/download/v$Version/tailwindcss-windows-x64.exe"
    Write-Host "Downloading Tailwind CLI $Version ..."
    Invoke-WebRequest -Uri $url -OutFile $binary
}

$outDir = Join-Path $root "static\css"
New-Item -ItemType Directory -Force -Path $outDir | Out-Null
$out = Join-Path $outDir "tailwind.css"

Push-Location $root
try {
    & $binary -c tailwind.config.js -i tailwind/input.css -o $out --minify
} finally {
    Pop-Location
}

Write-Host "Wrote $out"
