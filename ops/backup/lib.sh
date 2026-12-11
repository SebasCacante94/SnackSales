#!/usr/bin/env sh
# Shared helpers for the provider-agnostic SnackSales backup tooling.
#
# The scripts talk to the running stack through Docker Compose, stream the
# database and the media volume out, encrypt on the host, and write a
# self-describing run directory. They never mount the backup destination into
# the application container, so the app cannot read, alter or delete a backup.
#
# All paths and credentials are environment configuration. Nothing here is
# specific to a backup provider: the operator decides how the BACKUP_DIR is
# copied off the host (rclone, restic, rsync, object storage, ...).

set -eu

# Git Bash on Windows rewrites POSIX arguments passed to docker.exe (``/media``
# would become ``C:/Program Files/Git/media``). Container paths must stay as
# written; the variable is inert on Linux.
export MSYS_NO_PATHCONV=1

COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.yml}"
COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-}"
DB_SERVICE="${DB_SERVICE:-db}"
API_SERVICE="${API_SERVICE:-api}"
MEDIA_VOLUME="${MEDIA_VOLUME:-}"
MEDIA_HELPER_IMAGE="${MEDIA_HELPER_IMAGE:-alpine:3.20}"
RETENTION_DAILY="${RETENTION_DAILY:-7}"
RETENTION_WEEKLY="${RETENTION_WEEKLY:-4}"
QUIESCE="${QUIESCE:-0}"
ENCRYPTION="${ENCRYPTION:-age}"

LOG_FILE="${LOG_FILE:-${BACKUP_DIR:+${BACKUP_DIR}/backup.log}}"

START_EPOCH="$(date -u +%s)"
STARTED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

log() {
    if [ -n "$LOG_FILE" ]; then
        printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" | tee -a "$LOG_FILE" >&2
    else
        printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >&2
    fi
}

die() {
    log "ERROR: $*"
    # Only a failed *backup* run marks the missed-run detector. A refused or
    # failed restore is an operator event, not evidence that backups stopped.
    if [ "${MARK_FAILURES:-0}" = "1" ] && [ -n "${BACKUP_DIR:-}" ]; then
        printf '%s\n' "$START_EPOCH" > "${BACKUP_DIR}/.last_failure"
    fi
    exit 1
}

compose() {
    if [ -n "$COMPOSE_PROJECT_NAME" ]; then
        docker compose -f "$COMPOSE_FILE" -p "$COMPOSE_PROJECT_NAME" "$@"
    else
        docker compose -f "$COMPOSE_FILE" "$@"
    fi
}

# Resolve the named media volume. The production compose names it after the
# project (default: <directory>_prod_media_data); the operator can always pass
# MEDIA_VOLUME explicitly, which is what the local test procedure does.
resolve_media_volume() {
    if [ -n "$MEDIA_VOLUME" ]; then
        printf '%s\n' "$MEDIA_VOLUME"
        return 0
    fi
    project="${COMPOSE_PROJECT_NAME:-$(basename "$(pwd)")}"
    candidate="${project}_prod_media_data"
    if docker volume inspect "$candidate" >/dev/null 2>&1; then
        printf '%s\n' "$candidate"
        return 0
    fi
    die "MEDIA_VOLUME is required; could not find volume '${candidate}'"
}

# Read a POSTGRES_* value from the running database container, so the host
# script does not need the database credentials.
db_container_env() {
    compose exec -T "$DB_SERVICE" sh -c "printf '%s' \"\$$1\""
}

encrypt_file() {
    input="$1"
    output="$2"
    case "$ENCRYPTION" in
        age)
            [ -n "${AGE_RECIPIENT:-}" ] || die "AGE_RECIPIENT is required when ENCRYPTION=age"
            command -v age >/dev/null 2>&1 || die "age is not installed on the host"
            age --encrypt --recipient "$AGE_RECIPIENT" --output "$output" "$input"
            ;;
        gpg)
            [ -n "${GPG_RECIPIENT:-}" ] || die "GPG_RECIPIENT is required when ENCRYPTION=gpg"
            command -v gpg >/dev/null 2>&1 || die "gpg is not installed on the host"
            gpg --batch --yes --no-tty --trust-model always \
                --recipient "$GPG_RECIPIENT" --output "$output" --encrypt "$input"
            ;;
        none)
            [ "${ALLOW_UNENCRYPTED:-0}" = "1" ] || die "ENCRYPTION=none is only for local tests; set ALLOW_UNENCRYPTED=1"
            cp "$input" "$output"
            ;;
        *)
            die "Unsupported ENCRYPTION value: $ENCRYPTION"
            ;;
    esac
}

decrypt_file() {
    input="$1"
    output="$2"
    case "$ENCRYPTION" in
        age)
            [ -n "${AGE_IDENTITY:-}" ] || die "AGE_IDENTITY is required to decrypt an age backup"
            command -v age >/dev/null 2>&1 || die "age is not installed on the host"
            age --decrypt --identity "$AGE_IDENTITY" --output "$output" "$input"
            ;;
        gpg)
            command -v gpg >/dev/null 2>&1 || die "gpg is not installed on the host"
            gpg --batch --yes --no-tty --output "$output" --decrypt "$input"
            ;;
        none)
            cp "$input" "$output"
            ;;
        *)
            die "Unsupported ENCRYPTION value: $ENCRYPTION"
            ;;
    esac
}

# Keep the newest $2 run directories under $1 and delete the rest. Directory
# names are date/week identifiers, so sorting is chronological.
prune_runs() {
    parent="$1"
    keep="$2"
    [ -d "$parent" ] || return 0
    find "$parent" -mindepth 1 -maxdepth 1 -type d | sort | \
        awk -v keep="$keep" '{ names[NR] = $0 } END {
            for (i = 1; i <= NR - keep; i++) print names[i]
        }' | while IFS= read -r stale; do
            [ -n "$stale" ] || continue
            log "Retention: removing ${stale}"
            rm -rf "$stale"
        done
}

iso_week() {
    date -u +%G-W%V
}

is_sunday() {
    [ "$(date -u +%u)" = "7" ]
}
