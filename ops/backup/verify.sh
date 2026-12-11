#!/usr/bin/env sh
# Smoke-verify a restored SnackSales database and media target.
#
# It prints the row counts a restore must preserve (users, sales, sale items,
# receipt sequence, inventory movements and stock levels) and proves that every
# file referenced by a restored row exists in the restored media target. It
# never compares against the source: the numbers are evidence for the operator
# and the local restore test extracts them for a real equality check.
#
# Usage:
#   ./ops/backup/verify.sh --db snacksales_restore --media-dir /srv/.../media
#   ./ops/backup/verify.sh --db snacksales_restore --media-volume snacksales_restore_media

script_dir="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
. "${script_dir}/lib.sh"

target_db=""
media_dir=""
media_volume=""

while [ $# -gt 0 ]; do
    case "$1" in
        --db) target_db="$2"; shift 2 ;;
        --media-dir) media_dir="$2"; shift 2 ;;
        --media-volume) media_volume="$2"; shift 2 ;;
        *) die "Unknown argument: $1" ;;
    esac
done

[ -n "$target_db" ] || die "--db is required"
[ -n "$media_dir" ] || [ -n "$media_volume" ] \
    || die "Choose --media-dir or --media-volume"
[ -z "$media_dir" ] || [ -z "$media_volume" ] \
    || die "Use only one of --media-dir and --media-volume"

db_user="${RESTORE_DB_USER:-$(db_container_env POSTGRES_USER)}"

log "Row counts in ${target_db}"
compose exec -T "$DB_SERVICE" psql -U "$db_user" -d "$target_db" -tA -c "
    SELECT 'users=' || count(*) FROM accounts_user
    UNION ALL SELECT 'sales=' || count(*) FROM sales_sale
    UNION ALL SELECT 'sale_items=' || count(*) FROM sales_saleitem
    UNION ALL SELECT 'receipt_sequence=' || count(*) FROM sales_receiptsequence
    UNION ALL SELECT 'stock_movements=' || count(*) FROM inventory_stockmovement
    UNION ALL SELECT 'stock_levels=' || count(*) FROM inventory_stocklevel
    UNION ALL SELECT 'products_with_photo=' || count(*) FROM products_product WHERE photo <> ''
" || die "could not read the restored database"

files="$(mktemp "${TMPDIR:-/tmp}/snacksales-media.XXXXXX")"
cleanup() {
    status=$?
    rm -f "$files"
    exit "$status"
}
trap cleanup EXIT INT TERM

{
    compose exec -T "$DB_SERVICE" psql -U "$db_user" -d "$target_db" -tA -c \
        "SELECT photo FROM products_product WHERE photo <> '' ORDER BY photo"
    compose exec -T "$DB_SERVICE" psql -U "$db_user" -d "$target_db" -tA -c "
        SELECT field FROM (
            SELECT master AS field FROM company_companylogo
            UNION ALL SELECT display FROM company_companylogo
            UNION ALL SELECT small FROM company_companylogo
            UNION ALL SELECT site_icon_32 FROM company_companylogo
            UNION ALL SELECT site_icon_ico FROM company_companylogo
            UNION ALL SELECT apple_touch_icon FROM company_companylogo
        ) files WHERE field <> ''
    "
} | sed '/^[[:space:]]*$/d' > "$files" || die "could not read media references"

count="$(wc -l < "$files" | tr -d ' ')"
log "Checking ${count} referenced media files"

if [ -n "$media_dir" ]; then
    missing=0
    while IFS= read -r name; do
        if [ ! -f "${media_dir}/${name}" ]; then
            printf 'MISSING %s\n' "$name" >&2
            missing=1
        fi
    done < "$files"
else
    if docker run --rm -i -v "${media_volume}:/media:ro" "$MEDIA_HELPER_IMAGE" \
        sh -c '
            missing=0
            while IFS= read -r name; do
                [ -n "$name" ] || continue
                if [ ! -f "/media/$name" ]; then
                    printf "MISSING %s\n" "$name" >&2
                    missing=1
                fi
            done
            exit $missing
        ' < "$files"; then
        missing=0
    else
        missing=1
    fi
fi

[ "$missing" = "0" ] || die "Restored media is missing referenced files"

log "Verification passed"
