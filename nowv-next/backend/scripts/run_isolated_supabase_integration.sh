#!/usr/bin/env bash
set -euo pipefail

BACKEND_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LAB="$HOME/Documents/Nowv/nowv-supabase-lab"
SUPABASE="$HOME/.npm/_npx/aa8e5c70f9d8d161/node_modules/@supabase/cli-darwin-arm64/bin/supabase"
PSQL="/Applications/Postgres.app/Contents/Versions/latest/bin/psql"

cd "$BACKEND_DIR"

for path in "$LAB/supabase/config.toml" "$SUPABASE" "$PSQL"; do
    if [ ! -e "$path" ]; then
        echo "Required isolated test dependency missing: $path"
        exit 1
    fi
done

umask 077
ENV_FILE="$(mktemp "${TMPDIR:-/tmp}/nowv-isolated-supabase.XXXXXX")"
trap 'rm -f "$ENV_FILE"' EXIT

"$SUPABASE" --workdir "$LAB" status --env --output-format text > "$ENV_FILE"

set -a
source "$ENV_FILE"
set +a

: "${API_URL:?Missing isolated API_URL}"
: "${DB_URL:?Missing isolated DB_URL}"
: "${SERVICE_ROLE_KEY:?Missing isolated service-role key}"

export NOWV_ENVIRONMENT=test
export NOWV_SUPABASE_URL="$API_URL"
export NOWV_SUPABASE_SERVICE_KEY="$SERVICE_ROLE_KEY"
export NOWV_RATE_LIMIT_HMAC_SECRET="local-integration-rate-limit-secret-2026"
export NOWV_LIVEKIT_URL="ws://127.0.0.1:7880"
export NOWV_LIVEKIT_API_KEY="local-integration-key"
export NOWV_LIVEKIT_API_SECRET="nowv-local-integration-secret-2026-only"
export NOWV_TRUSTED_ORIGINS='["http://localhost:3000","http://localhost:5173"]'
export NOWV_SESSION_COOKIE_SECURE=false
export NOWV_TEST_DATABASE_URL="$DB_URL"
export NOWV_TEST_PSQL_BIN="$PSQL"
export NOWV_RUN_SUPABASE_INTEGRATION=1

echo "===== VERIFY ISOLATED TARGETS ====="
python3 - <<'PY'
import os
from urllib.parse import urlsplit

api = urlsplit(os.environ["NOWV_SUPABASE_URL"])
db = urlsplit(os.environ["NOWV_TEST_DATABASE_URL"])

if (api.scheme, api.hostname, api.port, api.path) != (
    "http", "127.0.0.1", 24863, ""
):
    raise SystemExit("Refusing API target outside isolated port 24863.")

if (db.scheme, db.hostname, db.port, db.path, db.username) != (
    "postgresql", "127.0.0.1", 27765, "/postgres", "postgres"
):
    raise SystemExit("Refusing database target outside isolated postgres:27765.")

print("Isolated API target verified: 127.0.0.1:24863")
print("Isolated database target verified: 127.0.0.1:27765/postgres")
PY

echo ""
echo "===== VERIFY REQUIRED SERVICES ====="
for endpoint in \
    "$NOWV_SUPABASE_URL/rest/v1/" \
    "$NOWV_SUPABASE_URL/auth/v1/health" \
    "$NOWV_SUPABASE_URL/storage/v1/status"; do
    code="$(curl -sS --max-time 30 -o /dev/null -w "%{http_code}" "$endpoint")"
    case "$code" in
        2??) echo "Service responded: HTTP $code" ;;
        *) echo "Service health check failed: HTTP $code"; exit 1 ;;
    esac
done

echo ""
echo "===== VERIFY PRIVATE ATTACHMENT BUCKET ====="
BUCKET_STATE="$("$PSQL" "$NOWV_TEST_DATABASE_URL" -X -At \
    -v ON_ERROR_STOP=1 -c \
    "SELECT public::text || '|' || file_size_limit::text
     FROM storage.buckets
     WHERE id = 'nowv-message-attachments';")"

if [ "$BUCKET_STATE" != "false|52428800" ]; then
    echo "Attachment bucket missing or has unexpected settings. Refusing to test."
    exit 1
fi

echo "Private attachment bucket verified: 50 MiB."

echo ""
echo "===== RUN FOUR SUPABASE INTEGRATION SUITES ====="
.venv/bin/python -m pytest -v \
    tests/integration/test_auth_supabase_e2e.py \
    tests/integration/test_messaging_supabase_e2e.py \
    tests/integration/test_marketplace_supabase_e2e.py \
    tests/integration/test_calling_supabase_e2e.py
