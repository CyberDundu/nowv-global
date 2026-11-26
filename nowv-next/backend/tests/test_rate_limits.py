import hashlib
import hmac

import pytest

from app.services.rate_limits import RateLimitService


class FakeRateLimitRepository:
    def __init__(self):
        self.calls = []

    def consume_rate_limit(self, **kwargs):
        self.calls.append(kwargs)
        return {
            "allowed": True,
            "remaining": 29,
            "retry_after_seconds": 0,
            "reset_at": "2026-11-22T22:05:00+00:00",
        }


SECRET = "test-rate-limit-secret-with-at-least-32-bytes"


def test_identity_hash_uses_hmac_sha256():
    repository = FakeRateLimitRepository()
    service = RateLimitService(repository, SECRET)

    expected = hmac.new(
        SECRET.encode(),
        b"192.0.2.10",
        hashlib.sha256,
    ).hexdigest()

    assert service.identity_hash("192.0.2.10") == expected
    assert len(expected) == 64


def test_equivalent_ip_addresses_have_same_identity_hash():
    repository = FakeRateLimitRepository()
    service = RateLimitService(repository, SECRET)

    assert service.identity_hash("2001:0db8:0:0:0:0:0:1") == (
        service.identity_hash("2001:db8::1")
    )


def test_different_secrets_produce_different_hashes():
    first = RateLimitService(FakeRateLimitRepository(), SECRET)
    second = RateLimitService(
        FakeRateLimitRepository(),
        "another-independent-secret-with-at-least-32-bytes",
    )

    assert first.identity_hash("192.0.2.10") != (
        second.identity_hash("192.0.2.10")
    )


@pytest.mark.parametrize("host", ["", "testclient", "not-an-ip", "192.0.2.999"])
def test_invalid_client_addresses_are_rejected(host):
    service = RateLimitService(FakeRateLimitRepository(), SECRET)

    with pytest.raises(ValueError):
        service.identity_hash(host)


def test_check_uses_configured_login_limit_and_repository():
    repository = FakeRateLimitRepository()
    service = RateLimitService(repository, SECRET)

    decision = service.check(
        scope="auth_login",
        client_host="192.0.2.10",
    )

    assert repository.calls == [{
        "scope": "auth_login",
        "subject_hash": service.identity_hash("192.0.2.10"),
        "max_requests": 30,
        "window_seconds": 60,
    }]
    assert decision.allowed is True
    assert decision.remaining == 29


def test_unknown_scope_is_rejected():
    service = RateLimitService(FakeRateLimitRepository(), SECRET)

    with pytest.raises(ValueError):
        service.check(scope="unknown", client_host="192.0.2.10")


def test_short_hmac_secret_is_rejected():
    with pytest.raises(ValueError):
        RateLimitService(FakeRateLimitRepository(), "too-short")


def test_check_subject_uses_hmac_and_configured_email_limit():
    repository = FakeRateLimitRepository()
    service = RateLimitService(repository, SECRET)
    email = "Person@Example.com"

    decision = service.check_subject(
        scope="auth_resend_email",
        subject=email,
    )

    expected_hash = hmac.new(
        SECRET.encode("utf-8"),
        b"auth_resend_email:person@example.com",
        hashlib.sha256,
    ).hexdigest()

    assert repository.calls == [{
        "scope": "auth_resend_email",
        "subject_hash": expected_hash,
        "max_requests": 3,
        "window_seconds": 3600,
    }]
    assert email not in str(repository.calls)
    assert decision.allowed is True


@pytest.mark.parametrize(
    ("scope", "max_requests", "window_seconds"),
    [
        ("auth_resend_verification", 5, 3600),
        ("auth_resend_email", 3, 3600),
        ("auth_verify_email", 20, 3600),
    ],
)
def test_check_subject_supports_email_verification_scopes(
    scope,
    max_requests,
    window_seconds,
):
    repository = FakeRateLimitRepository()
    service = RateLimitService(repository, SECRET)

    service.check_subject(
        scope=scope,
        subject="person@example.com",
    )

    assert repository.calls[0]["scope"] == scope
    assert repository.calls[0]["max_requests"] == max_requests
    assert repository.calls[0]["window_seconds"] == window_seconds


@pytest.mark.parametrize("subject", ["", "   "])
def test_check_subject_rejects_empty_subjects(subject):
    service = RateLimitService(FakeRateLimitRepository(), SECRET)

    with pytest.raises(ValueError):
        service.check_subject(
            scope="auth_resend_email",
            subject=subject,
        )


def test_check_subject_rejects_unknown_scope():
    service = RateLimitService(FakeRateLimitRepository(), SECRET)

    with pytest.raises(ValueError):
        service.check_subject(
            scope="unknown",
            subject="person@example.com",
        )
