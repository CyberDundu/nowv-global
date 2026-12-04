import pytest
from pydantic import ValidationError

from app.core.config import Settings, settings


def test_default_session_policy():
    assert settings.session_absolute_lifetime_days == 30
    assert settings.session_inactivity_timeout_days == 7
    assert settings.session_cookie_httponly is True
    assert settings.session_cookie_samesite == "lax"


def test_development_allows_local_http():
    config = Settings(_env_file=None, environment="development")
    assert config.session_cookie_secure is False


def test_production_rejects_insecure_cookie():
    with pytest.raises(ValidationError):
        Settings(environment="production")


def test_production_accepts_secure_cookie():
    config = Settings(
        _env_file=None,
        environment="production",
        session_cookie_secure=True,
        rate_limit_hmac_secret="test-rate-limit-secret-32-bytes-minimum",
        trusted_origins=["https://app.example.com"],
        supabase_url="https://example.supabase.co",
        supabase_service_key="test-service-key",
        smtp_host="mail.privateemail.com",
        smtp_username="info@nowvglobal.com",
        smtp_password="test-only-smtp-secret",
        email_from="info@nowvglobal.com",
        frontend_url="https://app.example.com",
    )
    assert config.session_cookie_secure is True
    assert config.rate_limit_hmac_secret is not None
    assert config.supabase_configured is True


def test_production_rejects_missing_supabase_configuration():
    with pytest.raises(
        ValidationError,
        match="Production requires Supabase URL and service key",
    ):
        Settings(
            _env_file=None,
            environment="production",
            session_cookie_secure=True,
            rate_limit_hmac_secret="test-rate-limit-secret-32-bytes-minimum",
            trusted_origins=["https://app.example.com"],
            smtp_host="mail.privateemail.com",
            smtp_username="info@nowvglobal.com",
            smtp_password="test-only-smtp-secret",
            email_from="info@nowvglobal.com",
            frontend_url="https://app.example.com",
        )


def test_production_rejects_http_trusted_origins():
    with pytest.raises(
        ValidationError,
        match="Production trusted origins must use HTTPS",
    ):
        Settings(
            _env_file=None,
            environment="production",
            session_cookie_secure=True,
            rate_limit_hmac_secret="test-rate-limit-secret-32-bytes-minimum",
            trusted_origins=["http://app.example.com"],
        )


def test_production_rejects_http_supabase_url():
    with pytest.raises(
        ValidationError,
        match="Production Supabase URL must use HTTPS",
    ):
        Settings(
            _env_file=None,
            environment="production",
            session_cookie_secure=True,
            rate_limit_hmac_secret="test-rate-limit-secret-32-bytes-minimum",
            trusted_origins=["https://app.example.com"],
            supabase_url="http://example.supabase.co",
            supabase_service_key="test-service-key",
        )


def test_production_requires_rate_limit_hmac_secret():
    with pytest.raises(ValidationError):
        Settings(
            environment="production",
            session_cookie_secure=True,
        )


def test_rate_limit_hmac_secret_must_be_at_least_32_bytes():
    with pytest.raises(ValidationError):
        Settings(rate_limit_hmac_secret="too-short")


def test_production_rejects_debug_mode():
    with pytest.raises(ValidationError):
        Settings(
            environment="production",
            session_cookie_secure=True,
            debug=True,
        )


def test_inactivity_cannot_exceed_absolute_lifetime():
    with pytest.raises(ValidationError):
        Settings(
            session_absolute_lifetime_days=5,
            session_inactivity_timeout_days=7,
        )


def test_http_only_cookie_is_required():
    with pytest.raises(ValidationError):
        Settings(session_cookie_httponly=False)


def test_samesite_none_requires_secure_cookie():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, session_cookie_samesite="none")


def test_supabase_settings_are_optional():
    config = Settings(_env_file=None)

    assert config.supabase_url is None
    assert config.supabase_service_key is None
    assert config.supabase_configured is False


def test_supabase_settings_must_be_configured_together():
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            supabase_url="https://example.supabase.co",
        )

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            supabase_service_key="test-secret",
        )


def test_supabase_configuration_accepts_valid_credentials():
    config = Settings(
        _env_file=None,
        supabase_url="https://example.supabase.co",
        supabase_service_key="test-secret",
    )

    assert config.supabase_configured is True
    assert config.supabase_service_key.get_secret_value() == "test-secret"
    assert "test-secret" not in repr(config)


def test_supabase_url_must_be_http_or_https():
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            supabase_url="file:///tmp/supabase",
            supabase_service_key="test-secret",
        )


def test_supabase_url_cannot_contain_embedded_credentials():
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            supabase_url="https://user:password@example.supabase.co",
            supabase_service_key="test-secret",
        )


def test_marketplace_reviewer_ids_are_empty_by_default():
    config = Settings(_env_file=None)

    assert config.marketplace_reviewer_ids == ""
    assert config.marketplace_reviewer_id_set == frozenset()


def test_marketplace_reviewer_ids_are_parsed_and_normalized():
    config = Settings(
        _env_file=None,
        marketplace_reviewer_ids=(
            "NOWV-STAFF001, NOWV-STAFF002,nowv-staff001"
        ),
    )

    assert config.marketplace_reviewer_id_set == frozenset({
        "NOWV-STAFF001",
        "NOWV-STAFF002",
    })


def test_marketplace_reviewer_ids_ignore_empty_entries():
    config = Settings(
        _env_file=None,
        marketplace_reviewer_ids=" , NOWV-STAFF001, ",
    )

    assert config.marketplace_reviewer_id_set == frozenset({
        "NOWV-STAFF001",
    })
