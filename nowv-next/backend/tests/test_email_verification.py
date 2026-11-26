import hashlib

import pytest

from app.services.email_verification import (
    EmailVerificationService,
    InvalidEmailVerificationToken,
    TOKEN_TTL_SECONDS,
)


class FakeRepository:
    def __init__(self):
        self.users = {}
        self.issued = []
        self.verify_result = {"verified": True, "user_id": "NOWV-TEST1234"}

    def get_user_by_identifier(self, identifier):
        return self.users.get(identifier)

    def issue_email_verification(self, **kwargs):
        self.issued.append(kwargs)
        return True

    def consume_email_verification(self, token_hash):
        self.consumed_hash = token_hash
        return self.verify_result


class FakeDelivery:
    def __init__(self):
        self.sent = []

    def send_verification_email(self, **kwargs):
        self.sent.append(kwargs)


@pytest.fixture
def setup_service():
    repository = FakeRepository()
    delivery = FakeDelivery()
    service = EmailVerificationService(repository, delivery)
    return service, repository, delivery


def test_send_for_user_stores_only_token_hash(setup_service):
    service, repository, delivery = setup_service
    user = {
        "nowv_id": "NOWV-TEST1234",
        "email": "customer@example.com",
        "email_verified_at": None,
    }

    service.send_for_user(user)

    assert len(repository.issued) == 1
    assert len(delivery.sent) == 1

    issued = repository.issued[0]
    sent = delivery.sent[0]

    assert issued["user_id"] == "NOWV-TEST1234"
    assert issued["ttl_seconds"] == TOKEN_TTL_SECONDS
    assert issued["token_hash"] == hashlib.sha256(
        sent["token"].encode("utf-8")
    ).hexdigest()
    assert sent["recipient"] == "customer@example.com"
    assert sent["token"] not in issued.values()


def test_send_for_verified_user_does_nothing(setup_service):
    service, repository, delivery = setup_service

    service.send_for_user({
        "nowv_id": "NOWV-TEST1234",
        "email": "customer@example.com",
        "email_verified_at": "2026-11-24T00:00:00Z",
    })

    assert repository.issued == []
    assert delivery.sent == []


def test_resend_normalizes_email_and_sends_for_pending_user(setup_service):
    service, repository, delivery = setup_service
    repository.users["customer@example.com"] = {
        "nowv_id": "NOWV-TEST1234",
        "email": "customer@example.com",
        "email_verified_at": None,
    }

    service.resend(" Customer@Example.com ")

    assert len(repository.issued) == 1
    assert delivery.sent[0]["recipient"] == "customer@example.com"


@pytest.mark.parametrize(
    "user",
    [
        None,
        {
            "nowv_id": "NOWV-TEST1234",
            "email": "customer@example.com",
            "email_verified_at": "2026-11-24T00:00:00Z",
        },
    ],
)
def test_resend_does_nothing_for_missing_or_verified_user(
    setup_service, user
):
    service, repository, delivery = setup_service
    if user is not None:
        repository.users["customer@example.com"] = user

    service.resend("customer@example.com")

    assert repository.issued == []
    assert delivery.sent == []


def test_verify_hashes_token_before_database_consumption(setup_service):
    service, repository, _ = setup_service

    user_id = service.verify("a-valid-example-verification-token")

    assert user_id == "NOWV-TEST1234"
    assert repository.consumed_hash == hashlib.sha256(
        b"a-valid-example-verification-token"
    ).hexdigest()


@pytest.mark.parametrize("token", ["", "short", None, 123])
def test_verify_rejects_malformed_tokens(setup_service, token):
    service, repository, _ = setup_service

    with pytest.raises(InvalidEmailVerificationToken):
        service.verify(token)

    assert not hasattr(repository, "consumed_hash")


def test_verify_rejects_expired_or_already_used_token(setup_service):
    service, repository, _ = setup_service
    repository.verify_result = {"verified": False, "user_id": None}

    with pytest.raises(InvalidEmailVerificationToken):
        service.verify("a-valid-example-verification-token")


def test_verify_rejects_invalid_repository_response(setup_service):
    service, repository, _ = setup_service
    repository.verify_result = {"verified": True, "user_id": None}

    with pytest.raises(InvalidEmailVerificationToken):
        service.verify("a-valid-example-verification-token")
