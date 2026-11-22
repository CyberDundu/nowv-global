import os
import hashlib
import secrets
import subprocess
from urllib.parse import urlsplit

import pytest

if os.getenv("NOWV_RUN_SUPABASE_INTEGRATION") != "1":
    pytest.skip(
        "Set NOWV_RUN_SUPABASE_INTEGRATION=1 to enable local Supabase tests.",
        allow_module_level=True,
    )

from fastapi.testclient import TestClient

from app.core.config import settings
from app.core.supabase import create_supabase_client
from app.main import app


def _trusted_origin():
    return "http" + "://" + "localhost:3000"


def test_registration_login_logout_round_trip():
    assert settings.environment == "test"
    assert settings.supabase_configured

    api_host = urlsplit(settings.supabase_url).hostname
    db_url = os.environ["NOWV_TEST_DATABASE_URL"]
    db_host = urlsplit(db_url).hostname

    assert api_host in {"127.0.0.1", "localhost"}
    assert db_host in {"127.0.0.1", "localhost"}

    origin = _trusted_origin()
    assert origin in settings.trusted_origins

    psql = os.environ["NOWV_TEST_PSQL_BIN"]
    username = "it_" + secrets.token_hex(9)
    password = "NowV-Local-Integration-2026!"
    cookie_name = settings.session_cookie_name

    db = create_supabase_client(settings)
    cleanup_sql = (
        "DELETE FROM public.nowv_user_sessions "
        "WHERE user_id IN (SELECT nowv_id FROM public.nowv_users "
        f"WHERE username = '{username}');\n"
        f"DELETE FROM public.nowv_users WHERE username = '{username}';\n"
    )

    try:
        with TestClient(app) as client:
            registered = client.post(
                "/api/v1/auth/register",
                json={
                    "username": username,
                    "display_name": "Integration Tester",
                    "preferred_lang": "English",
                    "password": password,
                },
                headers={"Origin": origin},
            )
            assert registered.status_code == 201, registered.text

            profile = registered.json()["user"]
            assert profile["username"] == username
            assert "nowv_id" not in profile
            assert "password_hash" not in profile

            registration_token = client.cookies.get(cookie_name)
            assert registration_token

            cookie_header = registered.headers.get("set-cookie", "").lower()
            assert "httponly" in cookie_header
            assert "samesite=lax" in cookie_header

            rows = (
                db.table("nowv_users")
                .select("nowv_id,username,password_hash")
                .eq("username", username)
                .execute()
                .data
            )
            assert len(rows) == 1
            user_id = rows[0]["nowv_id"]
            assert rows[0]["password_hash"].startswith("$argon2id$")

            me = client.get("/api/v1/auth/me")
            assert me.status_code == 200
            assert me.json()["user"]["username"] == username

            logged_in = client.post(
                "/api/v1/auth/login",
                json={"identifier": username, "password": password},
                headers={"Origin": origin},
            )
            assert logged_in.status_code == 200, logged_in.text

            login_token = client.cookies.get(cookie_name)
            assert login_token
            assert login_token != registration_token

            assert client.get("/api/v1/auth/me").status_code == 200

            logged_out = client.post(
                "/api/v1/auth/logout",
                headers={"Origin": origin},
            )
            assert logged_out.status_code == 200

            client.cookies.set(cookie_name, login_token)
            assert client.get("/api/v1/auth/me").status_code == 401

            client.cookies.set(cookie_name, registration_token)
            assert client.get("/api/v1/auth/me").status_code == 200

            client.cookies.set(cookie_name, registration_token)
            all_logged_out = client.post(
                "/api/v1/auth/logout-all",
                headers={"Origin": origin},
            )
            assert all_logged_out.status_code == 200
            assert all_logged_out.json()["revoked_sessions"] == 1

            for token in (registration_token, login_token):
                client.cookies.set(cookie_name, token)
                assert client.get("/api/v1/auth/me").status_code == 401

            sessions = (
                db.table("nowv_user_sessions")
                .select("id,revoked_at")
                .eq("user_id", user_id)
                .execute()
                .data
            )
            assert len(sessions) == 2
            assert all(row["revoked_at"] is not None for row in sessions)

    finally:
        cleanup = subprocess.run(
            [
                psql,
                "-d", db_url,
                "-X",
                "-v", "ON_ERROR_STOP=1",
                "-c", cleanup_sql,
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if cleanup.returncode != 0:
            pytest.fail(
                "Could not clean up temporary local test account: "
                + cleanup.stderr
            )


def test_auth_failure_paths_and_login_lockout():
    assert settings.environment == "test"

    api_host = urlsplit(settings.supabase_url).hostname
    db_url = os.environ["NOWV_TEST_DATABASE_URL"]
    db_host = urlsplit(db_url).hostname

    assert api_host in {"127.0.0.1", "localhost"}
    assert db_host in {"127.0.0.1", "localhost"}

    origin = _trusted_origin()
    assert origin in settings.trusted_origins

    username = "it_" + secrets.token_hex(9)
    password = "NowV-Local-Integration-2026!"
    psql = os.environ["NOWV_TEST_PSQL_BIN"]
    db = create_supabase_client(settings)

    attempt_key = None

    try:
        with TestClient(app) as client:
            registered = client.post(
                "/api/v1/auth/register",
                json={
                    "username": username,
                    "display_name": "Failure Tester",
                    "preferred_lang": "English",
                    "password": password,
                },
                headers={"Origin": origin},
            )
            assert registered.status_code == 201, registered.text

            rows = (
                db.table("nowv_users")
                .select("nowv_id")
                .eq("username", username)
                .execute()
                .data
            )
            assert len(rows) == 1

            user_id = rows[0]["nowv_id"]
            attempt_key = hashlib.sha256(
                user_id.strip().upper().encode("utf-8")
            ).hexdigest()

            # Existing username must not be registered twice.
            duplicate = client.post(
                "/api/v1/auth/register",
                json={
                    "username": username,
                    "display_name": "Duplicate Tester",
                    "preferred_lang": "English",
                    "password": password,
                },
                headers={"Origin": origin},
            )
            assert duplicate.status_code == 409, duplicate.text

            # An untrusted browser origin must be rejected.
            hostile_origin = "https" + "://" + "evil.example"
            untrusted = client.post(
                "/api/v1/auth/login",
                json={"identifier": username, "password": password},
                headers={"Origin": hostile_origin},
            )
            assert untrusted.status_code == 403, untrusted.text

            # The first five wrong passwords are rejected.
            for attempt in range(5):
                failed = client.post(
                    "/api/v1/auth/login",
                    json={
                        "identifier": username,
                        "password": "DefinitelyWrong-Password-2026!",
                    },
                    headers={"Origin": origin},
                )
                assert failed.status_code == 401, (
                    f"Wrong-password attempt {attempt + 1}: "
                    f"{failed.status_code} {failed.text}"
                )

            # The next request must be rate-limited, even with the correct password.
            locked = client.post(
                "/api/v1/auth/login",
                json={"identifier": username, "password": password},
                headers={"Origin": origin},
            )
            assert locked.status_code == 429, locked.text

            # Verify the real database recorded exactly five failures.
            attempts = (
                db.table("nowv_login_attempts")
                .select("failed_attempts,locked_until")
                .eq("attempt_key", attempt_key)
                .execute()
                .data
            )
            assert len(attempts) == 1
            assert attempts[0]["failed_attempts"] == 5
            assert attempts[0]["locked_until"] is not None

    finally:
        cleanup_sql = (
            "DELETE FROM public.nowv_user_sessions "
            "WHERE user_id IN (SELECT nowv_id FROM public.nowv_users "
            f"WHERE username = '{username}');\n"
        )

        if attempt_key:
            cleanup_sql += (
                "DELETE FROM public.nowv_login_attempts "
                f"WHERE attempt_key = '{attempt_key}';\n"
            )

        cleanup_sql += (
            f"DELETE FROM public.nowv_users WHERE username = '{username}';\n"
        )

        cleanup = subprocess.run(
            [
                psql,
                "-d", db_url,
                "-X",
                "-v", "ON_ERROR_STOP=1",
                "-c", cleanup_sql,
            ],
            capture_output=True,
            text=True,
            check=False,
        )

        if cleanup.returncode != 0:
            pytest.fail(
                "Could not clean up temporary failure-test account: "
                + cleanup.stderr
            )
