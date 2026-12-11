#!/usr/bin/env sh
# Create one coherent SnackSales backup run.
#
# Layout of a run directory (under $BACKUP_DIR/daily/<run-id>/):
#
#   database.dump[.age|.gpg]   pg_dump custom format (pg_restore compatible)
#   media.tar.gz[.age|.gpg]    the whole media volume (product photos, logo)
#   SHA256SUMS                 checksum of every encrypted artifact
#   manifest.json              run id, database, media volume, encryption, files
#
# The destination is a host directory. The application container never mounts
# it and holds no credential for it, so the app cannot delete a backup. Copy
# the directory off the host with the provider/tool of your choice; this script
# deliberately knows nothing about object storage.
#
# QUIESCE=1 stops the API for the duration of the dump so the database and the
# media volume describe the same moment. Without it the two are captured a few
# seconds apart, which is acceptable for a low-traffic deployment but is not a
# transactional snapshot of both.
#
# Usage:
#   BACKUP_DIR=/var/backups/snacksales \
#   COMPOSE_FILE=docker-compose.yml \
#   ENCRYPTION=age AGE_RECIPIENT=age1... \
#   ./ops/backup/backup.sh

script_dir="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
. "${script_dir}/lib.sh"

: "${BACKUP_DIR:?BACKUP_DIR is required (host directory outside the app stack)}"

# A failed backup run must be visible to check.sh.
MARK_FAILURES=1

umask 077
mkdir -p "${BACKUP_DIR}/daily" "${BACKUP_DIR}/weekly" "${BACKUP_DIR}/.tmp"

run_id="$(date -u +%Y%m%dT%H%M%SZ)"
# The staging directory lives on the same filesystem as the published run, so
# the final rename is atomic. A crash leaves an unpublished directory under
# .tmp/ that check.sh never reports as a successful backup.
work_dir="$(mktemp -d "${BACKUP_DIR}/.tmp/run.XXXXXX")"
final_dir="${BACKUP_DIR}/daily/${run_id}"
api_stopped=0
week_stage=""

cleanup() {
    status=$?
    if [ "$api_stopped" = "1" ]; then
        log "Restarting ${API_SERVICE} after the coherent snapshot"
        compose start "$API_SERVICE" >/dev/null 2>&1 || log "WARNING: could not restart ${API_SERVICE}"
    fi
    if [ -n "$week_stage" ]; then
        rm -rf "$week_stage"
    fi
    rm -rf "$work_dir"
    exit "$status"
}
trap cleanup EXIT INT TERM

encryption_suffix() {
    case "$ENCRYPTION" in
        age) printf '%s' ".age" ;;
        gpg) printf '%s' ".gpg" ;;
        none) printf '%s' "" ;;
        *) die "Unsupported ENCRYPTION value: $ENCRYPTION" ;;
    esac
}

if [ "$QUIESCE" = "1" ]; then
    log "Stopping ${API_SERVICE} for a coherent database and media snapshot"
    compose stop "$API_SERVICE" >/dev/null
    api_stopped=1
fi

media_volume="$(resolve_media_volume)"
db_user="${BACKUP_DB_USER:-$(db_container_env POSTGRES_USER)}"
db_name="${BACKUP_DB_NAME:-$(db_container_env POSTGRES_DB)}"
suffix="$(encryption_suffix)"

log "Dumping database '${db_name}' (custom format)"
compose exec -T "$DB_SERVICE" pg_dump -Fc -U "$db_user" -d "$db_name" \
    > "${work_dir}/database.dump" || die "pg_dump failed"

log "Archiving media volume '${media_volume}'"
docker run --rm -v "${media_volume}:/media:ro" "$MEDIA_HELPER_IMAGE" \
    tar -C /media -czf - . > "${work_dir}/media.tar.gz" \
    || die "media archive failed"

if [ -n "$suffix" ]; then
    log "Encrypting run with ${ENCRYPTION}"
    encrypt_file "${work_dir}/database.dump" "${work_dir}/database.dump${suffix}"
    encrypt_file "${work_dir}/media.tar.gz" "${work_dir}/media.tar.gz${suffix}"
    rm -f "${work_dir}/database.dump" "${work_dir}/media.tar.gz"
else
    log "Storing the run unencrypted (local tests only)"
fi

(
    cd "$work_dir" || exit 1
    sha256sum "database.dump${suffix}" "media.tar.gz${suffix}" > SHA256SUMS
) || die "could not build SHA256SUMS"

finished_at="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
{
    printf '{\n'
    printf '  "run_id": "%s",\n' "$run_id"
    printf '  "started_at": "%s",\n' "$STARTED_AT"
    printf '  "finished_at": "%s",\n' "$finished_at"
    printf '  "host": "%s",\n' "$(hostname 2>/dev/null || printf unknown)"
    printf '  "database": {"name": "%s", "user": "%s", "format": "pg_dump-custom"},\n' "$db_name" "$db_user"
    printf '  "media": {"volume": "%s", "archive": "media.tar.gz%s"},\n' "$media_volume" "$suffix"
    printf '  "encryption": "%s",\n' "$ENCRYPTION"
    printf '  "files": [\n'
    first=1
    while IFS= read -r line; do
        sum="$(printf '%s\n' "$line" | awk '{print $1}')"
        name="$(printf '%s\n' "$line" | awk '{print $2}' | sed 's/^\*//')"
        [ -n "$name" ] || continue
        bytes="$(wc -c < "${work_dir}/${name}" | tr -d ' ')"
        if [ "$first" = "1" ]; then first=0; else printf ',\n'; fi
        printf '    {"name": "%s", "sha256": "%s", "bytes": %s}' "$name" "$sum" "$bytes"
    done < "${work_dir}/SHA256SUMS"
    printf '\n  ]\n}\n'
} > "${work_dir}/manifest.json" || die "could not build manifest.json"

[ -e "$final_dir" ] && die "Run directory already exists: ${final_dir}"
mv "$work_dir" "$final_dir" || die "could not publish the run to ${final_dir}"

if is_sunday; then
    week_dir="${BACKUP_DIR}/weekly/$(iso_week)"
    week_stage="${BACKUP_DIR}/.tmp/weekly.$$"
    rm -rf "$week_stage"
    cp -a "$final_dir" "$week_stage" || die "could not stage the weekly snapshot"
    rm -rf "$week_dir"
    mv "$week_stage" "$week_dir" || die "could not publish the weekly snapshot"
    log "Weekly snapshot written to ${week_dir}"
fi

prune_runs "${BACKUP_DIR}/daily" "$RETENTION_DAILY"
prune_runs "${BACKUP_DIR}/weekly" "$RETENTION_WEEKLY"

printf '%s %s\n' "$(date -u +%s)" "$run_id" > "${BACKUP_DIR}/.last_success"
rm -f "${BACKUP_DIR}/.last_failure"
log "Backup completed: ${final_dir}"

# Keep the shell quiet on success; the log already carries the details.
