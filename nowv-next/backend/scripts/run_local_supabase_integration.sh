#!/bin/bash
set -euo pipefail

BACKEND_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LAB="$HOME/Documents/Nowv/nowv-supabase-lab"
PSQL="/Applications/Postgres.app/Contents/Versions/latest/bin/psql"

cd "$BACKEND_DIR"

test -f "$LAB/.env.local" || {
    echo "Local Supabase credentials file not found."
    exit 1
}

test -x "$PSQL" || {
    echo "Postgres.app psql executable not found."
    exit 1
}

set -a
source "$LAB/.env.local"
set +a

: "${API_URL:?Missing local API_URL}"
: "${DB_URL:?Missing local DB_URL}"
: "${SERVICE_ROLE_KEY:?Missing local service key}"

export NOWV_RATE_LIMIT_HMAC_SECRET="local-integration-rate-limit-secret-2026"
export NOWV_ENVIRONMENT=test
export NOWV_LIVEKIT_URL="ws://127.0.0.1:7880"
export NOWV_LIVEKIT_API_KEY="local-integration-key"
export NOWV_LIVEKIT_API_SECRET="nowv-local-integration-secret-2026-only"
export NOWV_SUPABASE_URL="$API_URL"
export NOWV_SUPABASE_SERVICE_KEY="$SERVICE_ROLE_KEY"
export NOWV_TRUSTED_ORIGINS="$(.venv/bin/python -c 'import json; print(json.dumps(["http" + "://" + "localhost:3000", "http" + "://" + "localhost:5173"]))')"
export NOWV_SESSION_COOKIE_SECURE=false
export NOWV_TEST_DATABASE_URL="$DB_URL"
export NOWV_TEST_PSQL_BIN="$PSQL"
export NOWV_RUN_SUPABASE_INTEGRATION=1

python3 - <<'PY'
import os
from urllib.parse import urlsplit

for key in ("NOWV_SUPABASE_URL", "NOWV_TEST_DATABASE_URL"):
    host = urlsplit(os.environ[key]).hostname
    if host not in {"127.0.0.1", "localhost"}:
        raise SystemExit(f"Refusing non-local connection for {key}.")
print("Local API and database targets verified.")
PY

exec .venv/bin/python -m pytest -v \
    tests/integration/test_auth_supabase_e2e.py \
    tests/integration/test_messaging_supabase_e2e.py \
    tests/integration/test_marketplace_supabase_e2e.py \
    tests/integration/test_calling_supabase_e2e.py
