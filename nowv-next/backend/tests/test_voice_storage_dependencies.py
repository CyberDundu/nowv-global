import pytest
import supabase
from pydantic import SecretStr

from app.api import dependencies
from app.services.voice_storage import (
    PrivateVoiceStorage,
    SupabaseVoiceStorage,
)


@pytest.fixture(autouse=True)
def clear_voice_storage_cache():
    dependencies._create_voice_storage.cache_clear()
    yield
    dependencies._create_voice_storage.cache_clear()


@pytest.mark.parametrize("environment", ["development", "test"])
def test_nonproduction_uses_private_local_voice_storage(
    monkeypatch, environment
):
    monkeypatch.setattr(
        dependencies.settings, "environment", environment
    )

    storage = dependencies._create_voice_storage()

    assert isinstance(storage, PrivateVoiceStorage)


def test_production_uses_supabase_voice_storage(monkeypatch):
    monkeypatch.setattr(
        dependencies.settings, "environment", "production"
    )
    monkeypatch.setattr(
        dependencies.settings,
        "supabase_url",
        "https://nowv-test.supabase.co",
    )
    monkeypatch.setattr(
        dependencies.settings,
        "supabase_service_key",
        SecretStr("test-service-role-key"),
    )

    storage_client = object()
    calls = []

    def fake_create_client(url, key):
        calls.append((url, key))
        return storage_client

    monkeypatch.setattr(supabase, "create_client", fake_create_client)

    storage = dependencies._create_voice_storage()

    assert isinstance(storage, SupabaseVoiceStorage)
    assert storage.storage_client is storage_client
    assert calls == [
        ("https://nowv-test.supabase.co", "test-service-role-key")
    ]


def test_production_rejects_missing_supabase_configuration(monkeypatch):
    monkeypatch.setattr(
        dependencies.settings, "environment", "production"
    )
    monkeypatch.setattr(dependencies.settings, "supabase_url", None)
    monkeypatch.setattr(
        dependencies.settings, "supabase_service_key", None
    )

    with pytest.raises(RuntimeError, match="not configured"):
        dependencies._create_voice_storage()


def test_production_wraps_supabase_client_creation_failure(monkeypatch):
    monkeypatch.setattr(
        dependencies.settings, "environment", "production"
    )
    monkeypatch.setattr(
        dependencies.settings,
        "supabase_url",
        "https://nowv-test.supabase.co",
    )
    monkeypatch.setattr(
        dependencies.settings,
        "supabase_service_key",
        SecretStr("test-service-role-key"),
    )

    def fail_create_client(url, key):
        raise ValueError("Provider initialization failed.")

    monkeypatch.setattr(supabase, "create_client", fail_create_client)

    with pytest.raises(RuntimeError, match="unavailable"):
        dependencies._create_voice_storage()
