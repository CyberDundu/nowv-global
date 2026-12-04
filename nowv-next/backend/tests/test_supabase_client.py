from unittest.mock import patch

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.supabase import create_supabase_client


def test_factory_returns_none_when_supabase_is_not_configured():
    config = Settings(_env_file=None)

    assert create_supabase_client(config) is None


def test_factory_creates_database_client_with_authentication_headers():
    config = Settings(
        _env_file=None,
        supabase_url="https://example.supabase.co",
        supabase_service_key="test-secret",
    )

    with patch(
        "app.core.supabase.SyncPostgrestClient",
        return_value=object(),
    ) as client_factory:
        result = create_supabase_client(config)

    assert result is not None
    client_factory.assert_called_once_with(
        base_url="https://example.supabase.co/rest/v1",
        headers={
                "apikey": "test-secret",
                "Authorization": "Bearer test-secret",
            },
    )

    headers = client_factory.call_args.kwargs["headers"]
    assert headers["Authorization"] == "Bearer test-secret"


def test_factory_normalizes_trailing_slash_in_supabase_url():
    config = Settings(
        _env_file=None,
        supabase_url="https://example.supabase.co/",
        supabase_service_key="test-secret",
    )

    with patch(
        "app.core.supabase.SyncPostgrestClient",
        return_value=object(),
    ) as client_factory:
        create_supabase_client(config)

    assert client_factory.call_args.kwargs["base_url"] == (
        "https://example.supabase.co/rest/v1"
    )


def test_partial_supabase_configuration_is_rejected_before_factory_use():
    with patch("app.core.supabase.SyncPostgrestClient") as client_factory:
        with pytest.raises(ValidationError):
            Settings(
                _env_file=None,
                supabase_url="https://example.supabase.co",
            )

        client_factory.assert_not_called()


def test_actual_postgrest_request_sends_apikey_and_authorization():
    import httpx
    from postgrest import SyncPostgrestClient

    config = Settings(
        _env_file=None,
        supabase_url="https://example.supabase.co",
        supabase_service_key="local-test-secret",
    )

    captured_requests = []

    def mock_handler(request):
        captured_requests.append(request)
        return httpx.Response(200, json=[])

    def build_mock_client(*, base_url, headers):
        transport = httpx.MockTransport(mock_handler)
        http_client = httpx.Client(transport=transport)

        return SyncPostgrestClient(
            base_url=base_url,
            headers=headers,
            http_client=http_client,
        )

    with patch(
        "app.core.supabase.SyncPostgrestClient",
        side_effect=build_mock_client,
    ):
        client = create_supabase_client(config)

    assert client is not None

    try:
        client.from_("nowv_users").select("nowv_id").execute()
    finally:
        client.aclose()

    assert len(captured_requests) == 1

    request = captured_requests[0]

    assert request.headers["apikey"] == "local-test-secret"
    assert request.headers["authorization"] == "Bearer local-test-secret"
    assert request.url.path == "/rest/v1/nowv_users"

def test_actual_postgrest_request_sends_secret_key_without_bearer():
    import httpx
    from postgrest import SyncPostgrestClient

    config = Settings(
        _env_file=None,
        supabase_url="https://example.supabase.co",
        supabase_service_key="sb_secret_test-secret",
    )
    captured_requests = []

    def mock_handler(request):
        captured_requests.append(request)
        return httpx.Response(200, json=[])

    def build_mock_client(*, base_url, headers):
        http_client = httpx.Client(
            transport=httpx.MockTransport(mock_handler)
        )
        return SyncPostgrestClient(
            base_url=base_url,
            headers=headers,
            http_client=http_client,
        )

    with patch(
        "app.core.supabase.SyncPostgrestClient",
        side_effect=build_mock_client,
    ):
        client = create_supabase_client(config)

    try:
        client.from_("nowv_users").select("nowv_id").execute()
    finally:
        client.aclose()

    assert len(captured_requests) == 1
    request = captured_requests[0]
    assert request.headers["apikey"] == "sb_secret_test-secret"
    assert "authorization" not in request.headers
