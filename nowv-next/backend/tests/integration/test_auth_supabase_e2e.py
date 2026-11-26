from datetime import timedelta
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
from app.services.rate_limits import RateLimitService
from app.api.dependencies import get_email_verification_service
from app.repositories.supabase_auth import SupabaseAuthRepository
from app.services.email_verification import EmailVerificationService
from threading import Lock


_verification_tokens = {}
_verification_tokens_lock = Lock()


@pytest.fixture(autouse=True)
def integration_email_verification():
    class CapturingDelivery:
        def send_verification_email(self, *, recipient, token):
            with _verification_tokens_lock:
                _verification_tokens[recipient.lower()] = token

    def get_test_verification_service():
        repository = SupabaseAuthRepository(create_supabase_client(settings))
        return EmailVerificationService(repository, CapturingDelivery())

    _verification_tokens.clear()
    app.dependency_overrides[get_email_verification_service] = (
        get_test_verification_service
    )
    yield
    app.dependency_overrides.pop(get_email_verification_service, None)
    _verification_tokens.clear()


@pytest.fixture(autouse=True)
def integration_rate_limits(monkeypatch):
    monkeypatch.setattr(
        RateLimitService,
        "LIMITS",
        {
            "auth_login": (1000, 60),
            "auth_register": (1000, 3600),
            "auth_verify_email": (1000, 3600),
        },
    )


def _trusted_origin():
    return "http" + "://" + "localhost:3000"


def _register_and_verify(client, username, password, display_name="Integration Tester"):
    email = username + "@example.com"
    origin = _trusted_origin()

    registered = client.post(
        "/api/v1/auth/register",
        json={
            "username": username,
            "email": email,
            "display_name": display_name,
            "preferred_lang": "English",
            "password": password,
        },
        headers={"Origin": origin},
    )
    assert registered.status_code == 201, registered.text

    with _verification_tokens_lock:
        token = _verification_tokens.get(email.lower())

    assert token, f"No verification email was captured for {email}."

    verified = client.post(
        "/api/v1/auth/verify-email",
        json={"token": token},
        headers={"Origin": origin},
    )
    assert verified.status_code == 200, verified.text

    return registered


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
        with TestClient(app, client=("127.0.0.1", 12345)) as client:
            registered = _register_and_verify(
                client,
                username,
                password,
                display_name="Integration Tester",
            )

            assert registered.json()["email"] == username + "@example.com"
            assert "user" not in registered.json()
            assert "set-cookie" not in registered.headers

            rows = (
                db.table("nowv_users")
                .select("nowv_id,username,password_hash,email_verified_at")
                .eq("username", username)
                .execute()
                .data
            )
            assert len(rows) == 1
            user_id = rows[0]["nowv_id"]
            assert rows[0]["password_hash"].startswith("$argon2id$")
            assert rows[0]["email_verified_at"] is not None

            assert client.get("/api/v1/auth/me").status_code == 401

            logged_in = client.post(
                "/api/v1/auth/login",
                json={"identifier": username, "password": password},
                headers={"Origin": origin},
            )
            assert logged_in.status_code == 200, logged_in.text

            login_token = client.cookies.get(cookie_name)
            assert login_token

            cookie_header = logged_in.headers.get("set-cookie", "").lower()
            assert "httponly" in cookie_header
            assert "samesite=lax" in cookie_header
            assert ("secure" in cookie_header) == settings.session_cookie_secure
            assert "path=/" in cookie_header

            assert client.get("/api/v1/auth/me").status_code == 200

            logged_out = client.post(
                "/api/v1/auth/logout",
                headers={"Origin": origin},
            )
            assert logged_out.status_code == 200
            logout_cookie = logged_out.headers.get("set-cookie", "").lower()
            assert f"{cookie_name}=" in logout_cookie
            assert "max-age=0" in logout_cookie
            assert "httponly" in logout_cookie
            assert "samesite=lax" in logout_cookie
            assert ("secure" in logout_cookie) == settings.session_cookie_secure
            assert "path=/" in logout_cookie

            client.cookies.set(cookie_name, login_token)
            assert client.get("/api/v1/auth/me").status_code == 401

            second_login = client.post(
                "/api/v1/auth/login",
                json={"identifier": username, "password": password},
                headers={"Origin": origin},
            )
            assert second_login.status_code == 200, second_login.text

            from http.cookies import SimpleCookie

            response_cookie = SimpleCookie()
            response_cookie.load(second_login.headers.get("set-cookie", ""))
            assert cookie_name in response_cookie
            second_login_token = response_cookie[cookie_name].value
            assert second_login_token
            assert second_login_token != login_token

            client.cookies.set(cookie_name, second_login_token)
            all_logged_out = client.post(
                "/api/v1/auth/logout-all",
                headers={"Origin": origin},
            )
            assert all_logged_out.status_code == 200
            assert all_logged_out.json()["revoked_sessions"] == 1

            for token in (login_token, second_login_token):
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
        with TestClient(app, client=("127.0.0.1", 12345)) as client:
            registered = _register_and_verify(
                client,
                username,
                password,
                display_name="Failure Tester",
            )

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
                    "email": username + "@example.com",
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



def test_concurrent_registration_same_username():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    assert settings.environment == "test"

    api_host = urlsplit(settings.supabase_url).hostname
    db_url = os.environ["NOWV_TEST_DATABASE_URL"]
    db_host = urlsplit(db_url).hostname

    assert api_host in {"127.0.0.1", "localhost"}
    assert db_host in {"127.0.0.1", "localhost"}

    origin = _trusted_origin()
    assert origin in settings.trusted_origins

    worker_count = 5
    barrier = Barrier(worker_count)
    username = "race_" + secrets.token_hex(7)
    password = "NowV-Local-Race-Test-2026!"
    psql = os.environ["NOWV_TEST_PSQL_BIN"]
    db = create_supabase_client(settings)

    def register_at_same_time():
        with TestClient(app, client=("127.0.0.1", 12345)) as client:
            barrier.wait(timeout=20)
            return client.post(
                "/api/v1/auth/register",
                json={
                    "username": username,
                    "email": username + "@example.com",
                    "display_name": "Concurrent Tester",
                    "preferred_lang": "English",
                    "password": password,
                },
                headers={"Origin": origin},
            )

    try:
        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            futures = [
                executor.submit(register_at_same_time)
                for _ in range(worker_count)
            ]
            responses = [future.result(timeout=60) for future in futures]

        statuses = [response.status_code for response in responses]

        assert statuses.count(201) == 1, (
            f"Expected exactly one successful registration; got {statuses}. "
            f"Responses: {[r.text for r in responses]}"
        )
        assert statuses.count(409) == worker_count - 1, (
            f"Expected four username conflicts; got {statuses}. "
            f"Responses: {[r.text for r in responses]}"
        )

        users = (
            db.table("nowv_users")
            .select("nowv_id,username")
            .eq("username", username)
            .execute()
            .data
        )
        assert len(users) == 1
        user_id = users[0]["nowv_id"]

        sessions = (
            db.table("nowv_user_sessions")
            .select("id,user_id")
            .eq("user_id", user_id)
            .execute()
            .data
        )
        assert len(sessions) == 0

    finally:
        cleanup_sql = (
            "DELETE FROM public.nowv_user_sessions "
            "WHERE user_id IN (SELECT nowv_id FROM public.nowv_users "
            f"WHERE username = '{username}');"
            "\nDELETE FROM public.nowv_users "
            f"WHERE username = '{username}';"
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
                "Concurrent-registration cleanup failed: "
                + cleanup.stderr
            )



def test_concurrent_logins_create_independent_sessions():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    assert settings.environment == "test"

    api_host = urlsplit(settings.supabase_url).hostname
    db_url = os.environ["NOWV_TEST_DATABASE_URL"]

    assert api_host in {"127.0.0.1", "localhost"}
    assert urlsplit(db_url).hostname in {"127.0.0.1", "localhost"}

    origin = _trusted_origin()
    assert origin in settings.trusted_origins

    worker_count = 5
    barrier = Barrier(worker_count)
    username = "login_" + secrets.token_hex(7)
    password = "NowV-Local-Concurrency-2026!"
    cookie_name = settings.session_cookie_name
    psql = os.environ["NOWV_TEST_PSQL_BIN"]
    db = create_supabase_client(settings)

    try:
        # Create the account before starting concurrent login requests.
        with TestClient(app, client=("127.0.0.1", 12345)) as seed_client:
            _register_and_verify(
                seed_client,
                username,
                password,
                display_name="Login Concurrency Tester",
            )

        users = (
            db.table("nowv_users")
            .select("nowv_id")
            .eq("username", username)
            .execute()
            .data
        )
        assert len(users) == 1
        user_id = users[0]["nowv_id"]

        def login_at_same_time():
            with TestClient(app, client=("127.0.0.1", 12345)) as client:
                barrier.wait(timeout=20)

                response = client.post(
                    "/api/v1/auth/login",
                    json={
                        "identifier": username,
                        "password": password,
                    },
                    headers={"Origin": origin},
                )

                token = client.cookies.get(cookie_name)
                me_status = None

                if response.status_code == 200 and token:
                    me_status = client.get(
                        "/api/v1/auth/me"
                    ).status_code

                return response.status_code, token, me_status, response.text

        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            futures = [
                executor.submit(login_at_same_time)
                for _ in range(worker_count)
            ]
            results = [future.result(timeout=90) for future in futures]

        statuses = [item[0] for item in results]
        tokens = [item[1] for item in results]
        me_statuses = [item[2] for item in results]

        assert statuses == [200] * worker_count, (
            f"Concurrent login failures: {statuses}. "
            f"Responses: {[item[3] for item in results]}"
        )

        assert all(tokens), "A successful login did not issue a session cookie."
        assert len(set(tokens)) == worker_count, (
            "Concurrent logins received duplicate session tokens."
        )
        assert me_statuses == [200] * worker_count, (
            f"Authenticated profile checks failed: {me_statuses}"
        )

        sessions = (
            db.table("nowv_user_sessions")
            .select("id,token_hash,revoked_at")
            .eq("user_id", user_id)
            .execute()
            .data
        )

        # Five independent login sessions; registration creates none.
        assert len(sessions) == worker_count
        assert len({row["token_hash"] for row in sessions}) == worker_count
        assert all(row["revoked_at"] is None for row in sessions)

    finally:
        cleanup_sql = (
            "DELETE FROM public.nowv_user_sessions "
            "WHERE user_id IN (SELECT nowv_id FROM public.nowv_users "
            f"WHERE username = '{username}');"
            "\nDELETE FROM public.nowv_users "
            f"WHERE username = '{username}';"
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
                "Concurrent-login cleanup failed: " + cleanup.stderr
            )



def test_concurrent_failed_logins_enforce_atomic_lockout():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    worker_count = 10
    origin = _trusted_origin()
    db_url = os.environ["NOWV_TEST_DATABASE_URL"]
    psql = os.environ["NOWV_TEST_PSQL_BIN"]
    cookie_name = settings.session_cookie_name
    username = "it_" + secrets.token_hex(9)
    password = "NowV-Local-Integration-2026!"
    wrong_password = "Definitely-Wrong-Password-2026!"
    db = create_supabase_client(settings)

    with TestClient(app, client=("127.0.0.1", 12345)) as client:
        _register_and_verify(
            client,
            username,
            password,
            display_name="Lockout Test",
        )

    users = (
        db.table("nowv_users")
        .select("nowv_id")
        .eq("username", username)
        .execute()
        .data
    )
    assert len(users) == 1
    user_id = users[0]["nowv_id"]
    identifier_hash = hashlib.sha256(
        user_id.upper().encode("utf-8")
    ).hexdigest()

    barrier = Barrier(worker_count)

    def submit_wrong_password():
        with TestClient(app, client=("127.0.0.1", 12345)) as client:
            barrier.wait(timeout=20)
            response = client.post(
                "/api/v1/auth/login",
                json={
                    "identifier": username,
                    "password": wrong_password,
                },
                headers={"Origin": origin},
            )
            return response.status_code, response.text

    try:
        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            futures = [
                executor.submit(submit_wrong_password)
                for _ in range(worker_count)
            ]
            results = [future.result(timeout=90) for future in futures]

        statuses = [status for status, _ in results]
        assert all(status in {401, 429} for status in statuses), (
            f"Unexpected concurrent login responses: {results}"
        )
        assert 401 in statuses, (
            f"No failed-password response was returned: {statuses}"
        )

        attempts = (
            db.table("nowv_login_attempts")
            .select("attempt_key,failed_attempts,locked_until")
            .eq("attempt_key", identifier_hash)
            .execute()
            .data
        )
        assert len(attempts) == 1, attempts
        assert attempts[0]["failed_attempts"] == 5, attempts
        assert attempts[0]["locked_until"] is not None, attempts

        with TestClient(app, client=("127.0.0.1", 12345)) as client:
            blocked = client.post(
                "/api/v1/auth/login",
                json={
                    "identifier": username,
                    "password": password,
                },
                headers={"Origin": origin},
            )
        assert blocked.status_code == 429, blocked.text

    finally:
        cleanup_sql = (
            "DELETE FROM public.nowv_user_sessions "
            f"WHERE user_id = '{user_id}';\n"
            "DELETE FROM public.nowv_login_attempts "
            f"WHERE attempt_key = '{identifier_hash}';\n"
            "DELETE FROM public.nowv_users "
            f"WHERE nowv_id = '{user_id}';"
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
                "Concurrent-failed-login cleanup failed: "
                + cleanup.stderr
            )



def test_concurrent_logout_and_session_renewal():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    origin = _trusted_origin()
    db_url = os.environ["NOWV_TEST_DATABASE_URL"]
    psql = os.environ["NOWV_TEST_PSQL_BIN"]
    cookie_name = settings.session_cookie_name
    username = "it_" + secrets.token_hex(9)
    password = "NowV-Local-Integration-2026!"
    db = create_supabase_client(settings)

    try:
        with TestClient(app, client=("127.0.0.1", 12345)) as client:
            _register_and_verify(
                client,
                username,
                password,
                display_name="Session Race",
            )
            login = client.post(
                "/api/v1/auth/login",
                json={"identifier": username, "password": password},
                headers={"Origin": origin},
            )
            assert login.status_code == 200, login.text
            token = client.cookies.get(cookie_name)

        assert token, "Login did not issue a session cookie."
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        barrier = Barrier(2)

        def race_request(action):
            with TestClient(app, client=("127.0.0.1", 12345)) as client:
                client.cookies.set(cookie_name, token)
                barrier.wait(timeout=20)

                if action == "logout":
                    response = client.post(
                        "/api/v1/auth/logout",
                        headers={"Origin": origin},
                    )
                else:
                    response = client.get("/api/v1/auth/me")

                return response.status_code, response.text

        with ThreadPoolExecutor(max_workers=2) as executor:
            logout_future = executor.submit(race_request, "logout")
            renew_future = executor.submit(race_request, "renew")
            logout_result = logout_future.result(timeout=60)
            renew_result = renew_future.result(timeout=60)

        assert logout_result[0] in {200, 204}, (
            f"Logout failed: {logout_result}"
        )
        assert renew_result[0] in {200, 401}, (
            f"Unexpected concurrent renewal result: {renew_result}"
        )

        with TestClient(app, client=("127.0.0.1", 12345)) as client:
            client.cookies.set(cookie_name, token)
            after_logout = client.get("/api/v1/auth/me")
        assert after_logout.status_code == 401, (
            "A revoked session authenticated after logout completed: "
            + after_logout.text
        )

        sessions = (
            db.table("nowv_user_sessions")
            .select("token_hash,revoked_at")
            .eq("token_hash", token_hash)
            .execute()
            .data
        )
        assert len(sessions) == 1, sessions
        assert sessions[0]["revoked_at"] is not None, sessions

    finally:
        cleanup_sql = (
            "DELETE FROM public.nowv_user_sessions "
            "WHERE user_id IN (SELECT nowv_id FROM public.nowv_users "
            f"WHERE username = '{username}');\n"
            f"DELETE FROM public.nowv_users WHERE username = '{username}';"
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
                "Concurrent logout cleanup failed: " + cleanup.stderr
            )


def test_sessions_are_isolated_between_accounts():
    origin = _trusted_origin()
    psql = os.environ["NOWV_TEST_PSQL_BIN"]
    db_url = os.environ["NOWV_TEST_DATABASE_URL"]
    db = create_supabase_client(settings)
    username_a = "it_" + secrets.token_hex(9)
    username_b = "it_" + secrets.token_hex(9)
    password = "NowV-Local-Integration-2026!"

    try:
        with TestClient(app, client=("127.0.0.1", 12345)) as client_a, TestClient(app, client=("127.0.0.1", 12345)) as client_b:
            for client, username in (
                (client_a, username_a),
                (client_b, username_b),
            ):
                _register_and_verify(
                    client,
                    username,
                    password,
                    display_name="Isolation Tester",
                )
                login = client.post(
                    "/api/v1/auth/login",
                    json={"identifier": username, "password": password},
                    headers={"Origin": origin},
                )
                assert login.status_code == 200, login.text

            user_b = (
                db.table("nowv_users")
                .select("nowv_id")
                .eq("username", username_b)
                .single()
                .execute()
                .data
            )

            response_a = client_a.get(
                "/api/v1/auth/me",
                params={"user_id": user_b["nowv_id"]},
            )
            assert response_a.status_code == 200, response_a.text
            assert response_a.json()["user"]["username"] == username_a

            response_b = client_b.get("/api/v1/auth/me")
            assert response_b.status_code == 200, response_b.text
            assert response_b.json()["user"]["username"] == username_b

            logout = client_a.post(
                "/api/v1/auth/logout-all",
                headers={"Origin": origin},
            )
            assert logout.status_code == 200, logout.text
            assert logout.json()["revoked_sessions"] == 1

            assert client_a.get("/api/v1/auth/me").status_code == 401
            response_b = client_b.get("/api/v1/auth/me")
            assert response_b.status_code == 200, response_b.text
            assert response_b.json()["user"]["username"] == username_b

    finally:
        cleanup_sql = (
            "DELETE FROM public.nowv_user_sessions "
            "WHERE user_id IN (SELECT nowv_id FROM public.nowv_users "
            f"WHERE username IN ('{username_a}', '{username_b}')); "
            "DELETE FROM public.nowv_users "
            f"WHERE username IN ('{username_a}', '{username_b}');"
        )
        cleanup = subprocess.run(
            [psql, "-d", db_url, "-X", "-v", "ON_ERROR_STOP=1",
             "-c", cleanup_sql],
            capture_output=True,
            text=True,
            check=False,
        )
        if cleanup.returncode != 0:
            pytest.fail("Account isolation cleanup failed: " + cleanup.stderr)


def test_login_rejects_attacker_chosen_session_token():
    from http.cookies import SimpleCookie

    origin = _trusted_origin()
    psql = os.environ["NOWV_TEST_PSQL_BIN"]
    db_url = os.environ["NOWV_TEST_DATABASE_URL"]
    username = "fx_" + secrets.token_hex(9)
    password = "NowV-Local-Integration-2026!"
    cookie_name = settings.session_cookie_name
    attacker_token = "attacker-controlled-session-token"

    try:
        with TestClient(app, client=("127.0.0.1", 12345)) as victim:
            _register_and_verify(
                victim,
                username,
                password,
                display_name="Fixation Tester",
            )

            victim.cookies.set(cookie_name, attacker_token)

            login = victim.post(
                "/api/v1/auth/login",
                json={"identifier": username, "password": password},
                headers={"Origin": origin},
            )
            assert login.status_code == 200, login.text

            response_cookie = SimpleCookie()
            response_cookie.load(login.headers.get("set-cookie", ""))
            assert cookie_name in response_cookie
            issued_token = response_cookie[cookie_name].value
            assert issued_token
            assert issued_token != attacker_token

            assert victim.get("/api/v1/auth/me").status_code == 200

        with TestClient(app, client=("127.0.0.1", 12345)) as attacker:
            attacker.cookies.set(cookie_name, attacker_token)
            rejected = attacker.get("/api/v1/auth/me")
            assert rejected.status_code == 401, rejected.text

    finally:
        cleanup_sql = (
            "DELETE FROM public.nowv_user_sessions "
            "WHERE user_id IN (SELECT nowv_id FROM public.nowv_users "
            f"WHERE username = '{username}'); "
            f"DELETE FROM public.nowv_users WHERE username = '{username}';"
        )
        cleanup = subprocess.run(
            [psql, "-d", db_url, "-X", "-v", "ON_ERROR_STOP=1",
             "-c", cleanup_sql],
            capture_output=True,
            text=True,
            check=False,
        )
        if cleanup.returncode != 0:
            pytest.fail("Session fixation cleanup failed: " + cleanup.stderr)


@pytest.mark.parametrize(
    ("expires_delta", "absolute_delta"),
    [
        (timedelta(minutes=-5), timedelta(hours=1)),
        (timedelta(minutes=-10), timedelta(minutes=-5)),
    ],
    ids=["inactivity-expired", "absolute-expired"],
)
def test_expired_sessions_are_rejected(expires_delta, absolute_delta):
    from datetime import datetime, timedelta, timezone

    origin = _trusted_origin()
    psql = os.environ["NOWV_TEST_PSQL_BIN"]
    db_url = os.environ["NOWV_TEST_DATABASE_URL"]
    db = create_supabase_client(settings)
    username = "exp_" + secrets.token_hex(9)
    cookie_name = settings.session_cookie_name

    try:
        with TestClient(app, client=("127.0.0.1", 12345)) as client:
            password = "NowV-Local-Integration-2026!"
            _register_and_verify(
                client,
                username,
                password,
                display_name="Expiry Tester",
            )
            login = client.post(
                "/api/v1/auth/login",
                json={"identifier": username, "password": password},
                headers={"Origin": origin},
            )
            assert login.status_code == 200, login.text

            token = client.cookies.get(cookie_name)
            assert token
            token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
            now = datetime.now(timezone.utc)

            db.table("nowv_user_sessions").update({
                "created_at": (now - timedelta(hours=2)).isoformat(),
                "last_seen_at": (now - timedelta(minutes=30)).isoformat(),
                "expires_at": (now + expires_delta).isoformat(),
                "absolute_expires_at": (now + absolute_delta).isoformat(),
            }).eq("token_hash", token_hash).execute()

            rejected = client.get("/api/v1/auth/me")
            assert rejected.status_code == 401, rejected.text

    finally:
        cleanup_sql = (
            "DELETE FROM public.nowv_user_sessions "
            "WHERE user_id IN (SELECT nowv_id FROM public.nowv_users "
            f"WHERE username = '{username}'); "
            f"DELETE FROM public.nowv_users WHERE username = '{username}';"
        )
        cleanup = subprocess.run(
            [psql, "-d", db_url, "-X", "-v", "ON_ERROR_STOP=1",
             "-c", cleanup_sql],
            capture_output=True,
            text=True,
            check=False,
        )
        if cleanup.returncode != 0:
            pytest.fail("Expiry test cleanup failed: " + cleanup.stderr)


def test_session_renewal_never_exceeds_absolute_expiry():
    from datetime import datetime, timedelta, timezone

    origin = _trusted_origin()
    psql = os.environ["NOWV_TEST_PSQL_BIN"]
    db_url = os.environ["NOWV_TEST_DATABASE_URL"]
    db = create_supabase_client(settings)
    username = "cap_" + secrets.token_hex(9)
    cookie_name = settings.session_cookie_name

    try:
        with TestClient(app, client=("127.0.0.1", 12345)) as client:
            password = "NowV-Local-Integration-2026!"
            _register_and_verify(
                client,
                username,
                password,
                display_name="Expiry Cap Tester",
            )
            login = client.post(
                "/api/v1/auth/login",
                json={"identifier": username, "password": password},
                headers={"Origin": origin},
            )
            assert login.status_code == 200, login.text

            token = client.cookies.get(cookie_name)
            assert token
            token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()

            now = datetime.now(timezone.utc)
            initial_expiry = now + timedelta(minutes=1)
            absolute_expiry = now + timedelta(minutes=5)

            db.table("nowv_user_sessions").update({
                "expires_at": initial_expiry.isoformat(),
                "absolute_expires_at": absolute_expiry.isoformat(),
            }).eq("token_hash", token_hash).execute()

            renewed = client.get("/api/v1/auth/me")
            assert renewed.status_code == 200, renewed.text

            session = (
                db.table("nowv_user_sessions")
                .select("expires_at", "absolute_expires_at")
                .eq("token_hash", token_hash)
                .execute()
                .data[0]
            )

            actual_expiry = datetime.fromisoformat(session["expires_at"])
            actual_absolute = datetime.fromisoformat(
                session["absolute_expires_at"]
            )

            assert actual_expiry > initial_expiry
            assert actual_expiry == actual_absolute

    finally:
        cleanup_sql = (
            "DELETE FROM public.nowv_user_sessions "
            "WHERE user_id IN (SELECT nowv_id FROM public.nowv_users "
            f"WHERE username = '{username}'); "
            f"DELETE FROM public.nowv_users WHERE username = '{username}';"
        )
        cleanup = subprocess.run(
            [psql, "-d", db_url, "-X", "-v", "ON_ERROR_STOP=1",
             "-c", cleanup_sql],
            capture_output=True,
            text=True,
            check=False,
        )
        if cleanup.returncode != 0:
            pytest.fail("Expiry cap test cleanup failed: " + cleanup.stderr)


def test_profile_update_persists_in_local_supabase():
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
    username = "profile_it_" + secrets.token_hex(6)
    password = "NowV-Profile-Integration-2026!"
    db = create_supabase_client(settings)

    cleanup_sql = (
        "DELETE FROM public.nowv_user_sessions "
        "WHERE user_id IN (SELECT nowv_id FROM public.nowv_users "
        f"WHERE username = '{username}');\n"
        f"DELETE FROM public.nowv_users WHERE username = '{username}';\n"
    )

    try:
        with TestClient(app, client=("127.0.0.1", 12345)) as client:
            registered = _register_and_verify(
                client,
                username,
                password,
                display_name="Original Profile",
            )
            assert registered.status_code == 201

            login = client.post(
                "/api/v1/auth/login",
                json={"identifier": username, "password": password},
                headers={"Origin": origin},
            )
            assert login.status_code == 200, login.text
            assert client.cookies.get(settings.session_cookie_name)

            updated = client.patch(
                "/api/v1/auth/profile",
                json={
                    "display_name": "Updated Profile",
                    "preferred_lang": "French",
                },
                headers={"Origin": origin},
            )
            assert updated.status_code == 200, updated.text
            assert updated.json()["user"] == {
                "username": username,
                "display_name": "Updated Profile",
                "preferred_lang": "French",
            }

            current = client.get("/api/v1/auth/me")
            assert current.status_code == 200, current.text
            assert current.json()["user"] == updated.json()["user"]

            rows = (
                db.table("nowv_users")
                .select("username,display_name,preferred_lang")
                .eq("username", username)
                .execute()
                .data
            )
            assert len(rows) == 1
            assert rows[0] == {
                "username": username,
                "display_name": "Updated Profile",
                "preferred_lang": "French",
            }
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
                "Profile integration test cleanup failed: "
                + cleanup.stderr
            )


def test_profile_update_rejects_missing_session():
    with TestClient(app, client=("127.0.0.1", 12345)) as client:
        response = client.patch(
            "/api/v1/auth/profile",
            json={
                "display_name": "Unauthorized",
                "preferred_lang": "French",
            },
            headers={"Origin": _trusted_origin()},
        )

    assert response.status_code == 401, response.text


def test_me_rejects_missing_session():
    with TestClient(app, client=("127.0.0.1", 12345)) as client:
        response = client.get("/api/v1/auth/me")

    assert response.status_code == 401, response.text


def test_protected_auth_routes_reject_missing_session():
    origin = _trusted_origin()

    with TestClient(app, client=("127.0.0.1", 12345)) as client:
        headers = {"Origin": origin}

        claim = client.post(
            "/api/v1/auth/claim-username",
            json={"username": "unauthenticated_test"},
            headers=headers,
        )
        assert claim.status_code == 401, claim.text

        logout_all = client.post(
            "/api/v1/auth/logout-all",
            headers=headers,
        )
        assert logout_all.status_code == 401, logout_all.text

        logout = client.post(
            "/api/v1/auth/logout",
            headers=headers,
        )
        assert logout.status_code == 200, logout.text


def test_login_rate_limit_is_enforced_by_local_postgres(monkeypatch):
    monkeypatch.setitem(RateLimitService.LIMITS, "auth_login", (3, 60))

    origin = _trusted_origin()
    client_ip = f"198.51.100.{secrets.randbelow(254) + 1}"
    test_identifier = "rate_limit_" + secrets.token_hex(8)

    with TestClient(app, client=(client_ip, 12345)) as client:
        responses = [
            client.post(
                "/api/v1/auth/login",
                json={
                    "identifier": test_identifier,
                    "password": "WrongPassword123!",
                },
                headers={"Origin": origin},
            )
            for _ in range(3)
        ]

        assert [response.status_code for response in responses] == [
            401, 401, 401
        ]

        blocked = client.post(
            "/api/v1/auth/login",
            json={
                "identifier": test_identifier,
                "password": "WrongPassword123!",
            },
            headers={"Origin": origin},
        )

        assert blocked.status_code == 429
        assert int(blocked.headers["retry-after"]) > 0

def test_registration_rate_limit_is_enforced_by_local_postgres(monkeypatch):
    monkeypatch.setitem(RateLimitService.LIMITS, "auth_register", (2, 3600))

    origin = _trusted_origin()
    client_ip = f"198.51.100.{secrets.randbelow(254) + 1}"
    usernames = ["rl_" + secrets.token_hex(8) for _ in range(3)]
    psql = os.environ["NOWV_TEST_PSQL_BIN"]
    db_url = os.environ["NOWV_TEST_DATABASE_URL"]

    secret = settings.rate_limit_hmac_secret
    assert secret is not None
    subject_hash = RateLimitService(
        repository=None,
        secret=secret.get_secret_value(),
    ).identity_hash(client_ip)

    username_list = ", ".join(f"'{username}'" for username in usernames)
    cleanup_sql = (
        "DELETE FROM public.nowv_user_sessions "
        "WHERE user_id IN (SELECT nowv_id FROM public.nowv_users "
        f"WHERE username IN ({username_list}));\n"
        "DELETE FROM public.nowv_users "
        f"WHERE username IN ({username_list});\n"
        "DELETE FROM public.nowv_rate_limits "
        "WHERE scope = 'auth_register' "
        f"AND subject_hash = '{subject_hash}';"
    )

    try:
        with TestClient(app, client=(client_ip, 12345)) as client:
            responses = [
                client.post(
                    "/api/v1/auth/register",
                    json={
                        "username": username,
                        "email": username + "@example.com",
                        "display_name": "Rate Limit Tester",
                        "preferred_lang": "English",
                        "password": "NowV-Local-Integration-2026!",
                    },
                    headers={"Origin": origin},
                )
                for username in usernames[:2]
            ]

            assert [response.status_code for response in responses] == [
                201, 201
            ], [response.text for response in responses]

            blocked = client.post(
                "/api/v1/auth/register",
                json={
                    "username": usernames[2],
                    "email": usernames[2] + "@example.com",
                    "display_name": "Rate Limit Tester",
                    "preferred_lang": "English",
                    "password": "NowV-Local-Integration-2026!",
                },
                headers={"Origin": origin},
            )

            assert blocked.status_code == 429, blocked.text
            assert int(blocked.headers["retry-after"]) > 0

    finally:
        cleanup = subprocess.run(
            [
                psql, "-d", db_url, "-X",
                "-v", "ON_ERROR_STOP=1",
                "-c", cleanup_sql,
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if cleanup.returncode != 0:
            pytest.fail(
                "Could not clean up temporary registration rate-limit data: "
                + cleanup.stderr
            )


def test_concurrent_rate_limit_consumption_is_atomic_in_local_postgres():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    assert settings.environment == "test"

    api_host = urlsplit(settings.supabase_url).hostname
    db_url = os.environ["NOWV_TEST_DATABASE_URL"]
    db_host = urlsplit(db_url).hostname
    psql = os.environ["NOWV_TEST_PSQL_BIN"]

    assert api_host in {"127.0.0.1", "localhost"}
    assert db_host in {"127.0.0.1", "localhost"}

    worker_count = 30
    max_requests = 5
    scope = "auth_login"
    subject_hash = hashlib.sha256(
        secrets.token_bytes(32)
    ).hexdigest()

    barrier = Barrier(worker_count)

    consume_sql = (
        "SELECT CASE WHEN allowed THEN 'allowed' ELSE 'blocked' END "
        "FROM public.nowv_consume_rate_limit("
        f"'{scope}', '{subject_hash}', {max_requests}, 60);"
    )

    cleanup_sql = (
        "DELETE FROM public.nowv_rate_limits "
        f"WHERE scope = '{scope}' "
        f"AND subject_hash = '{subject_hash}';"
    )

    try:
        def consume_at_same_time():
            barrier.wait(timeout=30)

            result = subprocess.run(
                [
                    psql,
                    "-d", db_url,
                    "-X",
                    "-v", "ON_ERROR_STOP=1",
                    "-A", "-t",
                    "-c", consume_sql,
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=60,
            )

            assert result.returncode == 0, (
                "Rate-limit RPC failed: " + result.stderr
            )

            outcome = result.stdout.strip()

            assert outcome in {"allowed", "blocked"}, (
                f"Unexpected RPC response: {result.stdout!r}"
            )

            return outcome

        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            futures = [
                executor.submit(consume_at_same_time)
                for _ in range(worker_count)
            ]

            outcomes = [
                future.result(timeout=90)
                for future in futures
            ]

        assert outcomes.count("allowed") == max_requests, (
            f"Expected {max_requests} allowed requests; "
            f"got {outcomes.count('allowed')}."
        )

        assert outcomes.count("blocked") == (
            worker_count - max_requests
        ), (
            f"Unexpected blocked-request count: "
            f"{outcomes.count('blocked')}."
        )

        verification_sql = (
            "SELECT COUNT(*)::text || '|' || "
            "MAX(request_count)::text "
            "FROM public.nowv_rate_limits "
            f"WHERE scope = '{scope}' "
            f"AND subject_hash = '{subject_hash}';"
        )

        verification = subprocess.run(
            [
                psql,
                "-d", db_url,
                "-X",
                "-v", "ON_ERROR_STOP=1",
                "-A", "-t",
                "-c", verification_sql,
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )

        assert verification.returncode == 0, (
            "Could not verify database counter: "
            + verification.stderr
        )

        stored_state = verification.stdout.strip()

        assert stored_state == "1|6", (
            "Expected exactly one rate-limit record with "
            f"counter 6; database returned {stored_state!r}."
        )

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
            timeout=30,
        )

        if cleanup.returncode != 0:
            pytest.fail(
                "Could not clean up concurrent rate-limit test data: "
                + cleanup.stderr
            )


def test_login_reservation_release_preserves_failure_state():
    assert settings.environment == "test"

    db_url = os.environ["NOWV_TEST_DATABASE_URL"]
    db_host = urlsplit(db_url).hostname
    assert db_host in {"127.0.0.1", "localhost"}

    psql = os.environ["NOWV_TEST_PSQL_BIN"]
    attempt_key = secrets.token_hex(32)

    sql = f"""
    BEGIN;

    DO $$
    DECLARE
        v_reservation_id UUID;
        v_released BOOLEAN;
        v_failed_attempts INTEGER;
        v_reservation_count INTEGER;
    BEGIN
        SELECT r.reservation_id
        INTO v_reservation_id
        FROM public.nowv_reserve_login_attempt('{attempt_key}') AS r
        WHERE r.admitted IS TRUE;

        IF v_reservation_id IS NULL THEN
            RAISE EXCEPTION 'Reservation was not admitted.';
        END IF;

        UPDATE public.nowv_login_attempts
        SET failed_attempts = 2
        WHERE attempt_key = '{attempt_key}';

        SELECT r.released
        INTO v_released
        FROM public.nowv_release_login_attempt(v_reservation_id) AS r;

        IF v_released IS DISTINCT FROM TRUE THEN
            RAISE EXCEPTION 'First release did not succeed.';
        END IF;

        SELECT failed_attempts
        INTO v_failed_attempts
        FROM public.nowv_login_attempts
        WHERE attempt_key = '{attempt_key}';

        IF v_failed_attempts IS DISTINCT FROM 2 THEN
            RAISE EXCEPTION 'Failure count changed to %.',
                v_failed_attempts;
        END IF;

        SELECT r.released
        INTO v_released
        FROM public.nowv_release_login_attempt(v_reservation_id) AS r;

        IF v_released IS DISTINCT FROM FALSE THEN
            RAISE EXCEPTION 'Repeated release did not return false.';
        END IF;

        SELECT COUNT(*)::INTEGER
        INTO v_reservation_count
        FROM public.nowv_login_reservations
        WHERE attempt_key = '{attempt_key}';

        IF v_reservation_count <> 0 THEN
            RAISE EXCEPTION 'Reservation still exists.';
        END IF;

        RAISE NOTICE 'PASS: release succeeded.';
        RAISE NOTICE 'PASS: failure count remained 2.';
        RAISE NOTICE 'PASS: repeated release returned false.';
        RAISE NOTICE 'PASS: no reservation remains.';
    END;
    $$;

    ROLLBACK;
    """

    result = subprocess.run(
        [
            psql,
            "-d", db_url,
            "-X",
            "-v", "ON_ERROR_STOP=1",
        ],
        input=sql,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )

    assert result.returncode == 0, (
        "Login reservation release integration test failed:\n"
        + result.stdout
        + result.stderr
    )
    assert "PASS: release succeeded." in result.stderr
    assert "PASS: failure count remained 2." in result.stderr
    assert "PASS: repeated release returned false." in result.stderr
    assert "PASS: no reservation remains." in result.stderr
