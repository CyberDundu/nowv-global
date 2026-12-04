#!/usr/bin/env python3
"""Apply NowV's ordered database migrations to an explicitly selected database."""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parents[2]
BOOTSTRAP = ROOT / "database/bootstrap/000_create_nowv_users.sql"
MIGRATIONS = ROOT / "database/migrations"
HISTORY = "public.nowv_schema_migrations"
LOCK_ID = "73190420261204"
VERSION_RE = re.compile(r"^(\d{8}_\d{3})_.+\.sql$")


def fail(message: str) -> None:
    raise SystemExit(f"ERROR: {message}")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_sql(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        fail(f"Cannot read {path}: {exc}")


def connection_details(raw_url: str) -> tuple[str, dict[str, str]]:
    parsed = urlsplit(raw_url)
    if parsed.scheme not in ("postgres", "postgresql"):
        fail("Database URL must use postgres:// or postgresql://.")
    if not parsed.hostname or not parsed.path.strip("/"):
        fail("Database URL must include a host and database name.")

    username = unquote(parsed.username or "")
    password = unquote(parsed.password or "")
    if not username:
        fail("Database URL must include a database username.")

    host = parsed.hostname
    if ":" in host:
        host = f"[{host}]"
    port = f":{parsed.port}" if parsed.port else ""
    user_part = quote(username, safe="")
    safe_netloc = f"{user_part}@{host}{port}"
    safe_url = urlunsplit(
        (parsed.scheme, safe_netloc, parsed.path, parsed.query, "")
    )

    env = os.environ.copy()
    if password:
        env["PGPASSWORD"] = password
    env["PGCONNECT_TIMEOUT"] = "10"
    return safe_url, env


def psql(
    binary: str,
    database_url: str,
    env: dict[str, str],
    sql: str,
    *,
    quiet: bool = True,
) -> str:
    command = [
        binary, "-X", "-v", "ON_ERROR_STOP=1",
        "-A", "-t", "-F", "\t", "-d", database_url,
    ]
    if quiet:
        command.append("-q")

    result = subprocess.run(
        command,
        input=sql,
        text=True,
        capture_output=True,
        env=env,
    )
    if result.returncode:
        detail = result.stderr.strip() or "psql returned an error."
        fail(detail)
    return result.stdout.strip()


def migration_files() -> list[Path]:
    files = sorted(MIGRATIONS.glob("*.sql"))
    if not files:
        fail(f"No SQL migrations found in {MIGRATIONS}.")

    versions = []
    for path in files:
        match = VERSION_RE.match(path.name)
        if not match:
            fail(f"Unexpected migration filename: {path.name}")
        versions.append(match.group(1))

    if len(versions) != len(set(versions)):
        fail("Duplicate migration version numbers found.")
    return files


def strip_outer_transaction(path: Path) -> str:
    sql = read_sql(path)
    lines = sql.splitlines()
    begin_lines = [
        i for i, line in enumerate(lines)
        if re.fullmatch(r"\s*BEGIN;\s*", line, flags=re.IGNORECASE)
    ]
    commit_lines = [
        i for i, line in enumerate(lines)
        if re.fullmatch(r"\s*COMMIT;\s*", line, flags=re.IGNORECASE)
    ]

    if len(begin_lines) != 1 or len(commit_lines) != 1:
        fail(
            f"{path.name} must have exactly one standalone outer "
            "BEGIN; and one standalone COMMIT;."
        )
    if begin_lines[0] >= commit_lines[0]:
        fail(f"Invalid transaction boundaries in {path.name}.")
    if any(line.strip() for line in lines[commit_lines[0] + 1:]):
        fail(f"COMMIT; is not the final non-empty line in {path.name}.")

    del lines[commit_lines[0]]
    del lines[begin_lines[0]]
    return "\n".join(lines).strip()


def history_rows(
    binary: str, database_url: str, env: dict[str, str]
) -> list[tuple[str, str, str]]:
    sql = f"""
        SELECT version, filename, sha256
        FROM {HISTORY}
        ORDER BY version;
    """
    output = psql(binary, database_url, env, sql)
    rows = []
    for line in output.splitlines():
        if not line:
            continue
        fields = line.split("\t")
        if len(fields) != 3:
            fail("Migration history contains an unreadable row.")
        rows.append((fields[0], fields[1], fields[2]))
    return rows



def validate_history(rows, expected, *, require_complete=False):
    if not rows or rows[0][0] != "000_bootstrap":
        fail("Migration history is missing its required bootstrap record.")

    known = {
        version: (filename, checksum)
        for version, filename, checksum in expected
    }
    seen_versions = []

    for version, filename, checksum in rows:
        if version not in known:
            fail(f"Unexpected migration history version: {version}")

        expected_filename, expected_checksum = known[version]
        if filename != expected_filename:
            fail(f"Migration filename mismatch for version {version}.")
        if checksum != expected_checksum:
            fail(
                f"Checksum mismatch for {filename}. "
                "The applied migration file has changed."
            )
        seen_versions.append(version)

    expected_versions = [item[0] for item in expected]
    if seen_versions != expected_versions[:len(seen_versions)]:
        fail("Migration history has a gap or is out of order.")

    if require_complete and seen_versions != expected_versions:
        fail("Migration history is incomplete after migration processing.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--database-url",
        default=os.environ.get("NOWV_MIGRATION_DATABASE_URL"),
        help="Explicit PostgreSQL URL; alternatively set "
             "NOWV_MIGRATION_DATABASE_URL.",
    )
    parser.add_argument(
        "--psql",
        default=os.environ.get("NOWV_MIGRATION_PSQL_BIN")
        or shutil.which("psql")
        or "/Applications/Postgres.app/Contents/Versions/latest/bin/psql",
        help="Path to the psql executable.",
    )
    args = parser.parse_args()

    if not args.database_url:
        fail("Supply --database-url or NOWV_MIGRATION_DATABASE_URL.")
    if not Path(args.psql).is_file():
        fail(f"psql executable not found: {args.psql}")
    if not BOOTSTRAP.is_file():
        fail(f"Bootstrap SQL not found: {BOOTSTRAP}")

    database_url, env = connection_details(args.database_url)
    files = migration_files()
    bootstrap_sql = read_sql(BOOTSTRAP)
    bootstrap_hash = digest(BOOTSTRAP.read_bytes())

    expected = [
        ("000_bootstrap", "000_create_nowv_users.sql", bootstrap_hash)
    ]
    expected.extend(
        (
            VERSION_RE.match(path.name).group(1),
            path.name,
            digest(path.read_bytes()),
        )
        for path in files
    )

    # Bootstrap inspection and creation happen under the same transaction lock.
    init_sql = f"""
BEGIN;
SELECT pg_advisory_xact_lock({LOCK_ID});

SELECT CASE
    WHEN to_regclass('{HISTORY}') IS NOT NULL THEN 'true'
    ELSE 'false'
END AS history_exists
\\gset

\\if :history_exists
SELECT CASE
    WHEN to_regclass('public.nowv_users') IS NOT NULL THEN 'true'
    ELSE 'false'
END AS baseline_exists
\\gset
\\if :baseline_exists
\\echo Existing migration bootstrap verified.
\\else
\\echo ERROR: migration history exists but public.nowv_users is missing.
\\quit 3
\\endif
\\else
SELECT CASE
    WHEN NOT EXISTS (
        SELECT 1
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public'
          AND c.relkind IN ('r','p','v','m','S','f')
    ) THEN 'true'
    ELSE 'false'
END AS public_is_empty
\\gset
\\if :public_is_empty
CREATE TABLE {HISTORY} (
    version TEXT PRIMARY KEY,
    filename TEXT NOT NULL UNIQUE,
    sha256 TEXT NOT NULL
        CHECK (sha256 ~ '^[0-9a-f]{{64}}$'),
    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
{bootstrap_sql}
INSERT INTO {HISTORY} (version, filename, sha256)
VALUES ('000_bootstrap', '000_create_nowv_users.sql',
        '{bootstrap_hash}');
\\echo Applied bootstrap: 000_create_nowv_users.sql
\\else
\\echo ERROR: target public schema is not empty; refusing bootstrap.
\\quit 3
\\endif
\\endif

COMMIT;
"""
    psql(args.psql, database_url, env, init_sql, quiet=False)

    rows = history_rows(args.psql, database_url, env)
    validate_history(rows, expected)

    for path in files:
        version = VERSION_RE.match(path.name).group(1)
        checksum = digest(path.read_bytes())
        migration_sql = strip_outer_transaction(path)

        # Re-check this exact migration only after obtaining the lock.
        # A concurrent runner may have applied it while this process waited.
        apply_sql = f"""
BEGIN;
SELECT pg_advisory_xact_lock({LOCK_ID});

SELECT CASE
    WHEN EXISTS (
        SELECT 1 FROM {HISTORY} WHERE version = '{version}'
    ) THEN 'true'
    ELSE 'false'
END AS version_exists
\\gset

\\if :version_exists
SELECT CASE
    WHEN EXISTS (
        SELECT 1
        FROM {HISTORY}
        WHERE version = '{version}'
          AND filename = '{path.name}'
          AND sha256 = '{checksum}'
    ) THEN 'true'
    ELSE 'false'
END AS record_matches
\\gset
\\if :record_matches
\\echo Already applied: {path.name}
\\else
\\echo ERROR: conflicting migration history for {path.name}.
\\quit 3
\\endif
\\else
{migration_sql}
INSERT INTO {HISTORY} (version, filename, sha256)
VALUES ('{version}', '{path.name}', '{checksum}');
\\echo Applied: {path.name}
\\endif

COMMIT;
"""
        psql(args.psql, database_url, env, apply_sql, quiet=False)

    final_rows = history_rows(args.psql, database_url, env)
    validate_history(final_rows, expected, require_complete=True)

    print(f"Migration check complete: {len(files)} SQL migrations.")
    print("Database credentials were not printed.")


if __name__ == "__main__":
    main()
