from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID

import pytest

from app.repositories.supabase_sessions import SupabaseSessionRepository


SESSION_ID = "22790f0a-acac-45b1-be1b-dc2c295d0e55"
NOW = datetime(2026, 11, 21, 12, 0, tzinfo=timezone.utc)


class FakeResponse:
    def __init__(self, data):
        self.data = data


class FakeQuery:
    def __init__(self, response):
        self.response = response
        self.inserted = None

    def insert(self, payload):
        self.inserted = payload
        return self

    def execute(self):
        return self.response


class FakeSupabaseClient:
    def __init__(self):
        self.table_response = FakeResponse([{"id": SESSION_ID}])
        self.rpc_responses = {}
        self.last_table = None
        self.last_rpc = None

    def table(self, table_name):
        self.last_table = table_name
        return FakeQuery(self.table_response)

    def rpc(self, function_name, params):
        self.last_rpc = (function_name, params)
        return FakeQuery(self.rpc_responses[function_name])


def make_repository():
    client = FakeSupabaseClient()
    return SupabaseSessionRepository(client), client


def test_create_session_inserts_hash_and_session_metadata():
    repository, client = make_repository()

    session_id = repository.create_session(
        user_id="NOWV-TEST001",
        token_hash="a" * 64,
        device_name="MacBook",
        user_agent="Test Browser",
        created_at=NOW,
        expires_at=NOW + timedelta(days=7),
        absolute_expires_at=NOW + timedelta(days=30),
    )

    assert str(UUID(session_id)) == SESSION_ID
    assert client.last_table == "nowv_user_sessions"


def test_create_session_rejects_missing_database_confirmation():
    repository, client = make_repository()
    client.table_response = FakeResponse([])

    with pytest.raises(RuntimeError):
        repository.create_session(
            user_id="NOWV-TEST001",
            token_hash="a" * 64,
            device_name=None,
            user_agent=None,
            created_at=NOW,
            expires_at=NOW + timedelta(days=7),
            absolute_expires_at=NOW + timedelta(days=30),
        )


def test_authenticate_and_renew_calls_atomic_rpc():
    repository, client = make_repository()
    client.rpc_responses["nowv_authenticate_and_renew_session"] = FakeResponse(
        [{
            "session_id": SESSION_ID,
            "user_id": "NOWV-TEST001",
            "expires_at": "2026-11-28T12:00:00+00:00",
            "absolute_expires_at": "2026-12-21T12:00:00+00:00",
        }]
    )

    result = repository.authenticate_and_renew(
        token_hash="b" * 64,
        now=NOW,
        inactivity_timeout=timedelta(days=7),
    )

    assert result is not None
    assert result.session_id == SESSION_ID
    assert result.user_id == "NOWV-TEST001"
    assert result.expires_at == NOW + timedelta(days=7)
    assert client.last_rpc == (
        "nowv_authenticate_and_renew_session",
        {
            "p_token_hash": "b" * 64,
            "p_inactivity_timeout_seconds": 604800,
        },
    )


def test_authenticate_returns_none_for_unknown_or_expired_token():
    repository, client = make_repository()
    client.rpc_responses["nowv_authenticate_and_renew_session"] = FakeResponse(
        []
    )

    result = repository.authenticate_and_renew(
        token_hash="c" * 64,
        now=NOW,
        inactivity_timeout=timedelta(days=7),
    )

    assert result is None


def test_authenticate_rejects_malformed_rpc_result():
    repository, client = make_repository()
    client.rpc_responses["nowv_authenticate_and_renew_session"] = FakeResponse(
        [{"session_id": "not-a-uuid"}]
    )

    with pytest.raises(RuntimeError):
        repository.authenticate_and_renew(
            token_hash="c" * 64,
            now=NOW,
            inactivity_timeout=timedelta(days=7),
        )


def test_revoke_current_session_calls_rpc():
    repository, client = make_repository()
    client.rpc_responses["nowv_revoke_session"] = FakeResponse(True)

    assert repository.revoke_session(
        token_hash="d" * 64,
        revoked_at=NOW,
    )
    assert client.last_rpc == (
        "nowv_revoke_session",
        {"p_token_hash": "d" * 64},
    )


def test_revoke_current_session_returns_false_when_not_found():
    repository, client = make_repository()
    client.rpc_responses["nowv_revoke_session"] = FakeResponse(False)

    assert not repository.revoke_session(
        token_hash="d" * 64,
        revoked_at=NOW,
    )


def test_revoke_all_sessions_calls_rpc():
    repository, client = make_repository()
    client.rpc_responses["nowv_revoke_all_user_sessions"] = FakeResponse(3)

    assert repository.revoke_all_sessions(
        user_id="NOWV-TEST001",
        revoked_at=NOW,
    ) == 3

    assert client.last_rpc == (
        "nowv_revoke_all_user_sessions",
        {"p_user_id": "NOWV-TEST001"},
    )


def test_revoke_all_sessions_rejects_invalid_count():
    repository, client = make_repository()
    client.rpc_responses["nowv_revoke_all_user_sessions"] = FakeResponse(True)

    with pytest.raises(RuntimeError):
        repository.revoke_all_sessions(
            user_id="NOWV-TEST001",
            revoked_at=NOW,
        )


def test_repository_rejects_missing_response_data():
    repository, client = make_repository()
    client.table_response = SimpleNamespace()

    with pytest.raises(RuntimeError):
        repository.create_session(
            user_id="NOWV-TEST001",
            token_hash="e" * 64,
            device_name=None,
            user_agent=None,
            created_at=NOW,
            expires_at=NOW + timedelta(days=7),
            absolute_expires_at=NOW + timedelta(days=30),
        )


def test_repository_works_with_real_postgrest_client():
    import httpx
    from postgrest import SyncPostgrestClient

    requests = []

    def mock_handler(request):
        requests.append(request)

        if request.url.path.endswith("/nowv_user_sessions"):
            return httpx.Response(
                201,
                json=[{"id": SESSION_ID}],
            )

        if request.url.path.endswith(
            "/rpc/nowv_authenticate_and_renew_session"
        ):
            return httpx.Response(
                200,
                json=[{
                    "session_id": SESSION_ID,
                    "user_id": "NOWV-TEST001",
                    "expires_at": "2026-11-28T12:00:00+00:00",
                    "absolute_expires_at": "2026-12-21T12:00:00+00:00",
                }],
            )

        return httpx.Response(404, json={"message": "Not found"})

    http_client = httpx.Client(
        transport=httpx.MockTransport(mock_handler)
    )

    client = SyncPostgrestClient(
        base_url="https://example.supabase.co/rest/v1",
        headers={"apikey": "local-test-secret"},
        http_client=http_client,
    )

    repository = SupabaseSessionRepository(client)

    try:
        created_id = repository.create_session(
            user_id="NOWV-TEST001",
            token_hash="a" * 64,
            device_name="MacBook",
            user_agent="Test Browser",
            created_at=NOW,
            expires_at=NOW + timedelta(days=7),
            absolute_expires_at=NOW + timedelta(days=30),
        )

        authenticated = repository.authenticate_and_renew(
            token_hash="a" * 64,
            now=NOW,
            inactivity_timeout=timedelta(days=7),
        )
    finally:
        client.aclose()

    assert created_id == SESSION_ID
    assert authenticated is not None
    assert authenticated.session_id == SESSION_ID
    assert authenticated.user_id == "NOWV-TEST001"

    assert len(requests) == 2

    insert_request, rpc_request = requests

    assert insert_request.method == "POST"
    assert insert_request.url.path.endswith("/nowv_user_sessions")
    assert insert_request.headers["apikey"] == "local-test-secret"
    assert "authorization" not in insert_request.headers

    insert_payload = insert_request.read()
    assert b'"user_id":"NOWV-TEST001"' in insert_payload
    assert b'"token_hash":"' + (b"a" * 64) + b'"' in insert_payload

    assert rpc_request.method == "POST"
    assert rpc_request.url.path.endswith(
        "/rpc/nowv_authenticate_and_renew_session"
    )
    assert rpc_request.headers["apikey"] == "local-test-secret"
    assert "authorization" not in rpc_request.headers
    assert b'"p_inactivity_timeout_seconds":604800' in rpc_request.read()
