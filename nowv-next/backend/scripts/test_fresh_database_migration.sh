#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
PSQL="${NOWV_MIGRATION_PSQL_BIN:-/Applications/Postgres.app/Contents/Versions/latest/bin/psql}"
HOST="127.0.0.1"
PORT="27765"
DB_USER="postgres"
ADMIN_DB="postgres"
DB_NAME="nowv_fresh_migration_check_20261204"
DB_MARKER="NOWV disposable migration test database; safe to remove after verification"
CONFIRM="CREATE_NOWV_FRESH_MIGRATION_CHECK_20261204"

if [[ "${NOWV_FRESH_TEST_CONFIRM:-}" != "$CONFIRM" ]]; then
    echo "Refusing to run: explicit disposable-database confirmation is required."
    exit 1
fi

if [[ -z "${PGPASSWORD:-}" ]]; then
    echo "Refusing to run: set PGPASSWORD in the environment for this local test."
    exit 1
fi

if [[ ! -x "$PSQL" ]]; then
    echo "ERROR: psql executable not found: $PSQL"
    exit 1
fi

admin_psql() {
    "$PSQL" -X -h "$HOST" -p "$PORT" -U "$DB_USER" -d "$ADMIN_DB" \
        -v ON_ERROR_STOP=1 "$@"
}

echo "===== VERIFY ISOLATED SERVER ====="
server="$(admin_psql -At -c "SELECT current_setting('server_version_num')")"
if [[ "$server" -lt 170000 || "$server" -ge 180000 ]]; then
    echo "ERROR: expected PostgreSQL 17 on the isolated test server."
    exit 1
fi
echo "PostgreSQL version number: $server"

echo
echo "===== CHECK DISPOSABLE DATABASE OWNERSHIP ====="
exists="$(admin_psql -At -c "SELECT count(*) FROM pg_database WHERE datname = '$DB_NAME'")"
if [[ "$exists" == "0" ]]; then
    echo "Creating only $DB_NAME from template0."
    admin_psql -q -c "CREATE DATABASE $DB_NAME TEMPLATE template0"
    admin_psql -q -c "COMMENT ON DATABASE $DB_NAME IS '$DB_MARKER'"
else
    marker="$(admin_psql -At -c "SELECT COALESCE(shobj_description(oid, 'pg_database'), '') FROM pg_database WHERE datname = '$DB_NAME'")"
    if [[ "$marker" != "$DB_MARKER" ]]; then
        echo "ERROR: database exists but does not carry this test script's marker."
        echo "No database changes made."
        exit 1
    fi
    echo "Found the previously created, marked disposable test database."
fi

echo
echo "===== PREPARE MINIMAL SUPABASE BASELINE ====="
"$PSQL" -X -h "$HOST" -p "$PORT" -U "$DB_USER" -d "$DB_NAME" \
    -v ON_ERROR_STOP=1 -f "$ROOT/backend/scripts/fresh_migration_supabase_baseline.sql"

echo
echo "===== APPLY MIGRATIONS ====="
export NOWV_MIGRATION_DATABASE_URL="postgresql://postgres@$HOST:$PORT/$DB_NAME"
export NOWV_MIGRATION_PSQL_BIN="$PSQL"
python3 "$ROOT/backend/scripts/migrate_database.py"

echo
echo "===== VERIFY MIGRATION HISTORY AND STORAGE BUCKETS ====="
"$PSQL" -X -h "$HOST" -p "$PORT" -U "$DB_USER" -d "$DB_NAME" \
    -v ON_ERROR_STOP=1 -P pager=off -c "
SELECT count(*) AS applied_history_rows
FROM public.nowv_schema_migrations;

SELECT version, filename
FROM public.nowv_schema_migrations
ORDER BY version DESC
LIMIT 5;

SELECT id, public, file_size_limit
FROM storage.buckets
WHERE id IN (
    'nowv-voice-notes',
    'nowv-product-images',
    'nowv-message-attachments'
)
ORDER BY id;
"

echo
echo "Fresh database migration test completed."
echo "The disposable database was retained for inspection; nothing was dropped."
