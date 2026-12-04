import pytest
from pydantic import SecretStr, ValidationError

from app.core.config import Settings
from app.services.calling import (
    CALL_TOKEN_TTL_SECONDS,
    CallingConfigurationError,
    InvalidCallTokenInputError,
    LiveKitTokenService,
)


TEST_API_KEY = "nowv-test-livekit-key"
TEST_API_SECRET = "nowv-test-livekit-secret-with-at-least-32-bytes"


def make_development_settings(**overrides):
    values = {
        "_env_file": None,
        "environment": "development",
        "livekit_url": "ws://localhost:7880",
        "livekit_api_key": TEST_API_KEY,
        "livekit_api_secret": TEST_API_SECRET,
    }
    values.update(overrides)
    return Settings(**values)


def make_production_settings(**overrides):
    values = {
        "_env_file": None,
        "environment": "production",
        "session_cookie_secure": True,
        "rate_limit_hmac_secret": "test-rate-limit-secret-32-bytes-minimum",
        "trusted_origins": ["https://app.example.com"],
        "supabase_url": "https://nowv-test.supabase.co",
        "supabase_service_key": "test-service-role-key",
        "smtp_host": "mail.example.com",
        "smtp_username": "demo@example.com",
        "smtp_password": "test-smtp-password",
        "email_from": "demo@example.com",
        "frontend_url": "https://app.example.com",
        "livekit_url": "wss://nowv-test.livekit.cloud",
        "livekit_api_key": TEST_API_KEY,
        "livekit_api_secret": TEST_API_SECRET,
    }
    values.update(overrides)
    return Settings(**values)


def test_livekit_configuration_is_optional():
    config = Settings(_env_file=None)
    assert config.livekit_configured is False


def test_livekit_requires_all_three_credentials():
    with pytest.raises(ValidationError, match="configured together"):
        make_development_settings(livekit_api_secret=None)

    with pytest.raises(ValidationError, match="configured together"):
        make_development_settings(livekit_api_key=None)

    with pytest.raises(ValidationError, match="configured together"):
        make_development_settings(livekit_url=None)


def test_livekit_accepts_valid_development_endpoint():
    config = make_development_settings()
    assert config.livekit_configured is True


def test_livekit_rejects_invalid_endpoint():
    with pytest.raises(ValidationError, match="valid WS"):
        make_development_settings(livekit_url="https://example.com")

    with pytest.raises(ValidationError, match="valid WS"):
        make_development_settings(livekit_url="ws://user:pass@example.com")

    with pytest.raises(ValidationError, match="valid WS"):
        make_development_settings(livekit_url="ws://example.com/path")


def test_livekit_api_secret_requires_at_least_32_bytes():
    with pytest.raises(ValidationError, match="at least 32 bytes"):
        make_development_settings(livekit_api_secret="short-secret")


def test_livekit_secrets_are_not_exposed_in_settings_repr():
    config = make_development_settings()
    rendered = repr(config)
    assert TEST_API_KEY not in rendered
    assert TEST_API_SECRET not in rendered
    assert isinstance(config.livekit_api_key, SecretStr)
    assert isinstance(config.livekit_api_secret, SecretStr)


def test_production_requires_secure_livekit_endpoint():
    with pytest.raises(ValidationError, match="secure WSS"):
        make_production_settings(livekit_url="ws://nowv-test.livekit.cloud")


def test_production_accepts_secure_livekit_endpoint():
    config = make_production_settings()
    assert config.livekit_configured is True


def test_livekit_issues_voice_token_with_microphone_only():
    config = make_development_settings()
    service = LiveKitTokenService(config)

    result = service.issue_token(
        user_id="NOWV-DEMO-BUYER",
        call_id="5ce4a2a8-0c01-4d5a-9c93-6a237e4f0123",
        call_type="voice",
    )

    import jwt
    claims = jwt.decode(result["token"], options={"verify_signature": False})
    grants = claims["video"]

    assert result["server_url"] == "ws://localhost:7880"
    assert result["expires_in_seconds"] == CALL_TOKEN_TTL_SECONDS
    assert claims["sub"] == "NOWV-DEMO-BUYER"
    assert grants["room"] == "nowv-call-5ce4a2a8-0c01-4d5a-9c93-6a237e4f0123"
    assert grants["roomJoin"] is True
    assert grants["canPublish"] is True
    assert grants["canSubscribe"] is True
    assert grants["canPublishData"] is False
    assert grants["canPublishSources"] == ["microphone"]


def test_livekit_issues_video_token_with_camera_and_microphone():
    config = make_development_settings()
    service = LiveKitTokenService(config)

    result = service.issue_token(
        user_id="NOWV-DEMO-SELLER",
        call_id="5ce4a2a8-0c01-4d5a-9c93-6a237e4f0123",
        call_type="video",
    )

    import jwt
    claims = jwt.decode(result["token"], options={"verify_signature": False})
    grants = claims["video"]

    assert grants["canPublishSources"] == ["microphone", "camera"]


@pytest.mark.parametrize(
    ("user_id", "call_id", "call_type"),
    [
        ("", "5ce4a2a8-0c01-4d5a-9c93-6a237e4f0123", "voice"),
        ("NOWV-USER", "invalid", "voice"),
        ("NOWV-USER", "5ce4a2a8-0c01-4d5a-9c93-6a237e4f0123", "group"),
    ],
)
def test_livekit_rejects_invalid_token_inputs(user_id, call_id, call_type):
    service = LiveKitTokenService(make_development_settings())

    with pytest.raises(InvalidCallTokenInputError):
        service.issue_token(
            user_id=user_id,
            call_id=call_id,
            call_type=call_type,
        )


def test_livekit_token_issuer_rejects_missing_configuration():
    service = LiveKitTokenService(Settings(_env_file=None))

    with pytest.raises(CallingConfigurationError):
        service.issue_token(
            user_id="NOWV-USER",
            call_id="5ce4a2a8-0c01-4d5a-9c93-6a237e4f0123",
            call_type="voice",
        )
