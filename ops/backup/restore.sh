#!/usr/bin/env sh
# Restore one SnackSales backup run into a target database and media target.
#
# Safety rules:
# * the target database must not exist unless RESTORE_ALLOW_OVERWRITE=1;
# * the target database cannot be the stack's own POSTGRES_DB unless
#   RESTORE_ALLOW_PRODUCTION_DB=1 (a deliberate, separate opt-in);
# * the media target must be empty unless RESTORE_ALLOW_MEDIA_OVERWRITE=1;
# * the encrypted artifacts are verified against SHA256SUMS before decryption;
# * the private decryption key is read from AGE_IDENTITY (age) or the host GPG
#   keyring; it is never copied into the repository or the application image.
#
# The running database container performs createdb/dropdb/pg_restore. In a real
# deployment give the restore operator a separate role (CREATEDB) instead of
# reusing the application role; see ops/backup/README.md.
#
# Usage:
#   ./ops/backup/restore.sh \
#     --backup-dir /var/backups/snacksales/daily/20261211T020000Z \
#     --target-db snacksales_restore \
#     --media-dir /srv/snacksales-restore/media \
#     --yes

script_dir="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
. "${script_dir}/lib.sh"

umask 077

backup_run=""
target_db=""
media_dir=""
media_volume=""
confirmed="0"

usage() {
    sed -n '2,40p' "$0" | sed 's/^# \{0,1\}//'
    exit 1
}

while [ $# -gt 0 ]; do
    case "$1" in
        --backup-dir) backup_run="$2"; shift 2 ;;
        --target-db) target_db="$2"; shift 2 ;;
        --media-dir) media_dir="$2"; shift 2 ;;
        --media-volume) media_volume="$2"; shift 2 ;;
        --yes) confirmed="1"; shift ;;
        -h|--help) usage ;;
        *) die "Unknown argument: $1" ;;
    esac
done

[ -n "$backup_run" ] || die "--backup-dir is required"
[ -d "$backup_run" ] || die "Backup run not found: $backup_run"
[ -n "$target_db" ] || die "--target-db is required"
[ "$confirmed" = "1" ] || die "Refusing to restore without --yes"

[ -n "$media_dir" ] || [ -n "$media_volume" ] \
    || die "Choose --media-dir or --media-volume"
[ -z "$media_dir" ] || [ -z "$media_volume" ] \
    || die "Use only one of --media-dir and --media-volume"

# Detect the artifact encryption from the file actually present, so an operator
# cannot pair an age artifact with an unrelated ENCRYPTION setting by accident.
if [ -f "${backup_run}/database.dump.age" ]; then
    ENCRYPTION="age"
elif [ -f "${backup_run}/database.dump.gpg" ]; then
    ENCRYPTION="gpg"
else
    ENCRYPTION="none"
fi
export ENCRYPTION

work_dir="$(mktemp -d "${TMPDIR:-/tmp}/snacksales-restore.XXXXXX")"
cleanup() {
    status=$?
    rm -rf "$work_dir"
    exit "$status"
}
trap cleanup EXIT INT TERM

log "Verifying checksums in ${backup_run}"
(
    cd "$backup_run" || exit 1
    sha256sum -c SHA256SUMS
) || die "Checksum verification failed"

suffix=""
case "$ENCRYPTION" in
    age) suffix=".age" ;;
    gpg) suffix=".gpg" ;;
esac

log "Decrypting with ${ENCRYPTION}"
decrypt_file "${backup_run}/database.dump${suffix}" "${work_dir}/database.dump"
decrypt_file "${backup_run}/media.tar.gz${suffix}" "${work_dir}/media.tar.gz"

db_user="${RESTORE_DB_USER:-$(db_container_env POSTGRES_USER)}"

# A drill must never wear the production database's name by accident. The
# overwrite flags are already explicit, but this is a second, separate guard:
# even RESTORE_ALLOW_OVERWRITE=1 does not opt into replacing the application
# database. That decision needs RESTORE_ALLOW_PRODUCTION_DB=1.
app_db="$(db_container_env POSTGRES_DB)"
if [ "$target_db" = "$app_db" ] && [ "${RESTORE_ALLOW_PRODUCTION_DB:-0}" != "1" ]; then
    die "Refusing to restore over the application database '${target_db}'; use a temporary target or set RESTORE_ALLOW_PRODUCTION_DB=1"
fi

compose exec -T "$DB_SERVICE" pg_restore --list < "${work_dir}/database.dump" \
    >/dev/null || die "Decrypted database dump is not a valid pg_restore archive"

db_exists="$(
    printf "SELECT 1 FROM pg_database WHERE datname = :'name';\n" | \
        compose exec -T "$DB_SERVICE" psql -U "$db_user" -d postgres -v name="$target_db" -tA
)"
db_exists="$(printf '%s' "$db_exists" | tr -d '[:space:]')"

if [ "$db_exists" = "1" ]; then
    if [ "${RESTORE_ALLOW_OVERWRITE:-0}" != "1" ]; then
        die "Target database '${target_db}' already exists; set RESTORE_ALLOW_OVERWRITE=1 to replace it"
    fi
    log "Dropping existing target database '${target_db}'"
    compose exec -T "$DB_SERVICE" dropdb --if-exists -U "$db_user" "$target_db" \
        || die "dropdb failed"
fi

log "Creating target database '${target_db}'"
compose exec -T "$DB_SERVICE" createdb -U "$db_user" "$target_db" \
    || die "createdb failed"

log "Restoring the database"
compose exec -T "$DB_SERVICE" pg_restore -U "$db_user" -d "$target_db" \
    --no-owner --no-acl < "${work_dir}/database.dump" \
    || die "pg_restore failed"

if [ -n "$media_dir" ]; then
    mkdir -p "$media_dir"
    entries="$(find "$media_dir" -mindepth 1 -maxdepth 1 | wc -l | tr -d ' ')"
    if [ "$entries" != "0" ] && [ "${RESTORE_ALLOW_MEDIA_OVERWRITE:-0}" != "1" ]; then
        die "Media target '${media_dir}' is not empty; set RESTORE_ALLOW_MEDIA_OVERWRITE=1 to extract into it"
    fi
    log "Extracting media into ${media_dir}"
    tar -C "$media_dir" -xzf "${work_dir}/media.tar.gz" \
        || die "media extraction failed"
    media_report="$media_dir"
else
    entries="$(docker run --rm -v "${media_volume}:/media:ro" "$MEDIA_HELPER_IMAGE" \
        sh -c 'find /media -mindepth 1 -maxdepth 1 | wc -l' | tr -d '[:space:]')"
    if [ "$entries" != "0" ] && [ "${RESTORE_ALLOW_MEDIA_OVERWRITE:-0}" != "1" ]; then
        die "Media volume '${media_volume}' is not empty; set RESTORE_ALLOW_MEDIA_OVERWRITE=1 to extract into it"
    fi
    log "Extracting media into volume ${media_volume}"
    docker run --rm -i -v "${media_volume}:/media" "$MEDIA_HELPER_IMAGE" \
        tar -C /media -xzf - < "${work_dir}/media.tar.gz" \
        || die "media extraction failed"
    media_report="volume:${media_volume}"
fi

log "Restore completed: database=${target_db} media=${media_report}"

if [ "${SKIP_VERIFY:-0}" != "1" ]; then
    if [ -n "$media_dir" ]; then
        "${script_dir}/verify.sh" --db "$target_db" --media-dir "$media_dir"
    else
        "${script_dir}/verify.sh" --db "$target_db" --media-volume "$media_volume"
    fi
fi
