from unittest.mock import patch

from pydantic import SecretStr

from app.api import dependencies


def test_new_supabase_secret_key_uses_apikey_only(monkeypatch):
    monkeypatch.setattr(
        dependencies.settings,
        "supabase_url",
        "https://example.supabase.co",
    )
    monkeypatch.setattr(
        dependencies.settings,
        "supabase_service_key",
        SecretStr("sb_secret_test-value"),
    )

    with patch(
        "app.api.dependencies.SyncStorageClient",
        return_value=object(),
    ) as factory, patch(
        "supabase.create_client",
    ) as legacy_factory:
        result = dependencies._create_supabase_storage_client()

    assert result is not None
    factory.assert_called_once_with(
        url="https://example.supabase.co/storage/v1",
        headers={"apikey": "sb_secret_test-value"},
    )
    legacy_factory.assert_not_called()
