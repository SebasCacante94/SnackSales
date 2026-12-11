#!/usr/bin/env sh
# Local, non-destructive proof of the backup/restore procedure.
#
# It exercises the real scripts against the running development stack:
#
# 1. generate a throwaway GPG key (the "offline" private key);
# 2. take a coherent database + media backup of the dev stack;
# 3. verify the encrypted checksums;
# 4. decrypt and restore into a temporary database and a temporary media
#    directory, with a separate target so the source is never touched;
# 5. compare users, sales, sale items, receipt sequence, inventory movements,
#    stock levels, product photos and the full media tree byte for byte;
# 6. prove the commands refuse to run with a missing artifact, a missing key or
#    a missing encryption recipient.
#
# Requirements: Docker Compose dev stack with the `db` service running, Git
# Bash (or any POSIX shell with docker, gpg and sha256sum).
#
# Usage: ops/backup/tests/local_restore_test.sh

set -eu
script_dir="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
repo_root="$(CDPATH= cd -- "${script_dir}/../../.." && pwd)"
cd "$repo_root"

COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.dev.yml}"
DB_SERVICE="${DB_SERVICE:-db}"
MEDIA_VOLUME="${MEDIA_VOLUME:-snacksales_dev_media_data}"
export COMPOSE_FILE DB_SERVICE MEDIA_VOLUME ENCRYPTION=gpg QUIESCE=0
export MSYS_NO_PATHCONV=1

work="$(mktemp -d "${TMPDIR:-/tmp}/snacksales-restore-test.XXXXXX")"
export GNUPGHOME="${work}/gnupg"
mkdir -p "$GNUPGHOME"
chmod 700 "$GNUPGHOME" 2>/dev/null || true

db_user="$(docker compose -f "$COMPOSE_FILE" exec -T "$DB_SERVICE" sh -c 'printf %s "$POSTGRES_USER"')"
db_name="$(docker compose -f "$COMPOSE_FILE" exec -T "$DB_SERVICE" sh -c 'printf %s "$POSTGRES_DB"')"
restore_db="snacksales_restore_test_$$"

cleanup() {
    status=$?
    docker compose -f "$COMPOSE_FILE" exec -T "$DB_SERVICE" \
        dropdb --if-exists -U "$db_user" "$restore_db" >/dev/null 2>&1 || true
    gpgconf --kill gpg-agent >/dev/null 2>&1 || true
    rm -rf "$work"
    exit "$status"
}
trap cleanup EXIT INT TERM

fail() {
    printf 'FAIL: %s\n' "$*" >&2
    exit 1
}

counts_sql="
    SELECT 'users=' || count(*) FROM accounts_user
    UNION ALL SELECT 'sales=' || count(*) FROM sales_sale
    UNION ALL SELECT 'sale_items=' || count(*) FROM sales_saleitem
    UNION ALL SELECT 'receipt_sequence=' || count(*) FROM sales_receiptsequence
    UNION ALL SELECT 'stock_movements=' || count(*) FROM inventory_stockmovement
    UNION ALL SELECT 'stock_levels=' || count(*) FROM inventory_stocklevel
    UNION ALL SELECT 'products_with_photo=' || count(*) FROM products_product WHERE photo <> ''
    ORDER BY 1
"
counts() {
    docker compose -f "$COMPOSE_FILE" exec -T "$DB_SERVICE" \
        psql -U "$db_user" -d "$1" -tA -c "$counts_sql"
}

source_counts="$(counts "$db_name")" || fail "could not read the source database"

printf '%s\n' "== generating throwaway GPG key"
gpg --batch --passphrase '' --quick-generate-key \
    "SnackSales Restore Test <test@example.invalid>" default default never >/dev/null 2>&1
export GPG_RECIPIENT="$(gpg --list-keys --with-colons | awk -F: '/^fpr/ { print $10; exit }')"
[ -n "$GPG_RECIPIENT" ] || fail "could not create the test GPG key"

export BACKUP_DIR="${work}/backups"
mkdir -p "$BACKUP_DIR"
printf '%s\n' "== taking the backup"
./ops/backup/backup.sh || fail "backup.sh failed"

run_dir="$(find "$BACKUP_DIR/daily" -mindepth 1 -maxdepth 1 -type d | sort | tail -1)"
[ -n "$run_dir" ] || fail "no run directory was published"
[ -f "${run_dir}/manifest.json" ] || fail "manifest.json missing"
[ -f "${run_dir}/SHA256SUMS" ] || fail "SHA256SUMS missing"
[ -f "${run_dir}/database.dump.gpg" ] || fail "encrypted database missing"
[ -f "${run_dir}/media.tar.gz.gpg" ] || fail "encrypted media missing"

printf '%s\n' "== verifying checksums"
(cd "$run_dir" && sha256sum -c SHA256SUMS >/dev/null) || fail "checksum verification failed"

printf '%s\n' "== checking the unencrypted local-test mode"
plain_dir="${work}/plain-backups"
mkdir -p "$plain_dir"
if ! BACKUP_DIR="$plain_dir" ENCRYPTION=none ALLOW_UNENCRYPTED=1 QUIESCE=0 \
    ./ops/backup/backup.sh >/dev/null 2>&1; then
    fail "backup.sh with ENCRYPTION=none failed"
fi
plain_run="$(ls -1d "$plain_dir"/daily/* 2>/dev/null | sort | tail -1)"
[ -n "$plain_run" ] || fail "unencrypted backup published no run"
[ -f "${plain_run}/database.dump" ] || fail "unencrypted database missing"
[ -f "${plain_run}/media.tar.gz" ] || fail "unencrypted media missing"

printf '%s\n' "== restoring into ${restore_db} and a temporary media directory"
media_target="${work}/media"
export RESTORE_ALLOW_OVERWRITE=1
export RESTORE_ALLOW_MEDIA_OVERWRITE=1
./ops/backup/restore.sh \
    --backup-dir "$run_dir" \
    --target-db "$restore_db" \
    --media-dir "$media_target" \
    --yes || fail "restore.sh failed"

printf '%s\n' "== comparing row counts"
restored_counts="$(counts "$restore_db")" || fail "could not read the restored database"
[ "$source_counts" = "$restored_counts" ] || {
    printf 'source:\n%s\nrestored:\n%s\n' "$source_counts" "$restored_counts" >&2
    fail "row counts differ after restore"
}

printf '%s\n' "== comparing the media tree"
source_files="$(docker run --rm -v "${MEDIA_VOLUME}:/media:ro" alpine:3.20 \
    sh -c 'cd /media && find . -type f | LC_ALL=C sort')"
restored_files="$(cd "$media_target" && find . -type f | LC_ALL=C sort)"
[ "$source_files" = "$restored_files" ] || fail "media file list differs after restore"

source_sums="$(docker run --rm -v "${MEDIA_VOLUME}:/media:ro" alpine:3.20 \
    sh -c 'cd /media && find . -type f -exec sha256sum {} +' | sed 's/^\([0-9a-f]*\) [ *]/\1 /' | LC_ALL=C sort)"
restored_sums="$(cd "$media_target" && find . -type f -exec sha256sum {} + | sed 's/^\([0-9a-f]*\) [ *]/\1 /' | LC_ALL=C sort)"
[ "$source_sums" = "$restored_sums" ] || fail "media bytes differ after restore"

printf '%s\n' "== checking failure modes"
empty_gnupg="${work}/empty-gnupg"
mkdir -p "$empty_gnupg"
chmod 700 "$empty_gnupg" 2>/dev/null || true
if GNUPGHOME="$empty_gnupg" ./ops/backup/restore.sh \
    --backup-dir "$run_dir" --target-db "${restore_db}_nokey" \
    --media-dir "${work}/media-nokey" --yes >/dev/null 2>&1; then
    fail "restore without the private key should fail"
fi

broken_run="${work}/broken-run"
cp -a "$run_dir" "$broken_run"
rm -f "${broken_run}/media.tar.gz.gpg"
if ./ops/backup/restore.sh \
    --backup-dir "$broken_run" --target-db "${restore_db}_nofile" \
    --media-dir "${work}/media-nofile" --yes >/dev/null 2>&1; then
    fail "restore with a missing artifact should fail"
fi

printf '%s\n' "== checking the production-database guard"
if RESTORE_ALLOW_OVERWRITE=1 ./ops/backup/restore.sh \
    --backup-dir "$run_dir" --target-db "$db_name" \
    --media-dir "${work}/media-prod-guard" --yes >/dev/null 2>&1; then
    fail "restore into the application database should be refused"
fi
[ "$(counts "$db_name")" = "$source_counts" ] \
    || fail "the application database changed during the refused restore"

if BACKUP_DIR="${work}/no-recipient" GPG_RECIPIENT="" ./ops/backup/backup.sh \
    >/dev/null 2>&1; then
    fail "backup without a recipient should fail"
fi
published="$(find "${work}/no-recipient/daily" -mindepth 1 -maxdepth 1 -type d 2>/dev/null | wc -l | tr -d ' ')"
[ "$published" = "0" ] || fail "a failed backup must not publish a run directory"

printf '%s\n' "== checking missed-run detection"
BACKUP_DIR="$BACKUP_DIR" ./ops/backup/check.sh || fail "check.sh rejected a fresh run"
sleep 1
if MAX_AGE_HOURS=0 BACKUP_DIR="$BACKUP_DIR" ./ops/backup/check.sh \
    >/dev/null 2>&1; then
    fail "check.sh should flag an expired run"
fi

printf '%s\n' "ALL BACKUP/RESTORE CHECKS PASSED"
