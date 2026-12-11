#!/usr/bin/env sh
# Detect a missed or failed backup run.
#
# This is the monitoring seam the provider does not give you: run it from cron
# after the backup window, from a systemd timer, or from the external monitor
# you already have. Exit 0 means the newest successful run is recent and its
# manifest/checksums are present; any other exit means investigate.
#
# Usage:
#   BACKUP_DIR=/var/backups/snacksales MAX_AGE_HOURS=26 ./ops/backup/check.sh

script_dir="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
. "${script_dir}/lib.sh"

: "${BACKUP_DIR:?BACKUP_DIR is required}"
MAX_AGE_HOURS="${MAX_AGE_HOURS:-26}"

fail() {
    printf 'BACKUP CHECK FAILED: %s\n' "$*" >&2
    exit 1
}

[ -f "${BACKUP_DIR}/.last_success" ] || fail "no successful run recorded"

read -r last_epoch last_run < "${BACKUP_DIR}/.last_success" || \
    fail "the success marker is unreadable"

now="$(date -u +%s)"
age="$((now - last_epoch))"
max="$((MAX_AGE_HOURS * 3600))"

if [ "$age" -gt "$max" ]; then
    fail "last success (${last_run}) is ${age}s old; maximum is ${max}s"
fi

if [ -s "${BACKUP_DIR}/.last_failure" ]; then
    failure_epoch="$(cat "${BACKUP_DIR}/.last_failure" | tr -d '[:space:]')"
    case "$failure_epoch" in
        ''|*[!0-9]*) fail "the failure marker is unreadable" ;;
    esac
    if [ "$failure_epoch" -gt "$last_epoch" ]; then
        fail "a failure was recorded after the last successful run"
    fi
fi

run_dir="${BACKUP_DIR}/daily/${last_run}"
[ -d "$run_dir" ] || fail "recorded run directory is missing: ${run_dir}"
[ -f "${run_dir}/manifest.json" ] || fail "manifest.json is missing"
[ -f "${run_dir}/SHA256SUMS" ] || fail "SHA256SUMS is missing"
(
    cd "$run_dir" || exit 1
    sha256sum -c SHA256SUMS >/dev/null
) || fail "checksums do not verify"

printf 'Backup check OK: %s (age %ss)\n' "$last_run" "$age"
