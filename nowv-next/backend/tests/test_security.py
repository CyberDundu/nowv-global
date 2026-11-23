import pytest

import app.core.security as security

from app.core.security import (
    hash_password,
    verify_password,
    password_hash_needs_upgrade,
)


def test_password_hash_and_verification():
    password = "Test-Only-Password-123!"
    stored_hash = hash_password(password)

    assert verify_password(password, stored_hash)


def test_password_hash_uses_argon2id():
    stored_hash = hash_password("Test-Only-Password-123!")
    assert stored_hash.startswith("$argon2id$")


def test_identical_passwords_produce_independent_hashes():
    password = "Test-Only-Password-123!"
    first_hash = hash_password(password)
    second_hash = hash_password(password)

    assert first_hash != second_hash
    assert verify_password(password, first_hash)
    assert verify_password(password, second_hash)


def test_wrong_password_is_rejected():
    stored_hash = hash_password("Test-Only-Password-123!")

    assert not verify_password("Wrong-Password-123!", stored_hash)


def test_empty_password_is_rejected():
    assert not verify_password("", "invalid-hash")


def test_malformed_hash_is_rejected():
    assert not verify_password("Some-Password-123!", "invalid-hash")


def test_new_hash_does_not_need_upgrade():
    stored_hash = hash_password("Test-Only-Password-123!")

    assert not password_hash_needs_upgrade(stored_hash)


def test_hash_password_rejects_empty_input():
    with pytest.raises(ValueError):
        hash_password("")



@pytest.mark.parametrize("operation", ["hash", "verify"])
def test_password_operations_reject_when_capacity_is_exhausted(operation):
    stored_hash = security.hash_password("Capacity-Test-Password-123!")
    acquired_active = 0
    acquired_waiters = 0

    try:
        for _ in range(security.PASSWORD_HASH_CONCURRENCY):
            assert security._password_slots.acquire(blocking=False)
            acquired_active += 1

        for _ in range(security.PASSWORD_MAX_WAITERS):
            assert security._password_waiters.acquire(blocking=False)
            acquired_waiters += 1

        with pytest.raises(security.PasswordCapacityExceeded):
            if operation == "hash":
                security.hash_password("Another-Capacity-Test-123!")
            else:
                security.verify_password(
                    "Capacity-Test-Password-123!",
                    stored_hash,
                )
    finally:
        for _ in range(acquired_waiters):
            security._password_waiters.release()

        for _ in range(acquired_active):
            security._password_slots.release()



@pytest.mark.parametrize(
    ("password", "expected", "terminal_event"),
    [
        ("Wrong-Capacity-Password-123!", False, "failure"),
        ("Capacity-Callback-Password-123!", True, "success"),
    ],
)
def test_password_callbacks_run_inside_capacity_slot(
    password, expected, terminal_event
):
    stored_hash = security.hash_password(
        "Capacity-Callback-Password-123!"
    )
    assert security._password_slots.acquire(blocking=False)

    events = []

    def record_event(name):
        assert not security._password_slots.acquire(blocking=False)
        events.append(name)

    try:
        result = security.verify_password(
            password,
            stored_hash,
            before_verify=lambda: record_event("before"),
            on_failure=lambda: record_event("failure"),
            on_success=lambda: record_event("success"),
        )
    finally:
        security._password_slots.release()

    assert result is expected
    assert events == ["before", terminal_event]


def test_session_token_generation():
    from app.core.security import generate_session_token

    token = generate_session_token()

    assert isinstance(token, str)
    assert len(token) == 43
    assert all(
        character.isalnum() or character in "-_"
        for character in token
    )


def test_session_tokens_are_independent():
    from app.core.security import generate_session_token

    tokens = {generate_session_token() for _ in range(100)}

    assert len(tokens) == 100


def test_session_token_hash_format():
    from app.core.security import hash_session_token

    digest = hash_session_token("test-session-token")

    assert len(digest) == 64
    assert all(character in "0123456789abcdef" for character in digest)


def test_session_token_verification():
    from app.core.security import (
        generate_session_token,
        hash_session_token,
        verify_session_token,
    )

    token = generate_session_token()
    stored_hash = hash_session_token(token)

    assert verify_session_token(token, stored_hash)


def test_wrong_session_token_is_rejected():
    from app.core.security import (
        generate_session_token,
        hash_session_token,
        verify_session_token,
    )

    stored_hash = hash_session_token(generate_session_token())

    assert not verify_session_token(
        generate_session_token(),
        stored_hash,
    )


def test_malformed_session_hash_is_rejected():
    from app.core.security import verify_session_token

    assert not verify_session_token("some-token", "invalid")
    assert not verify_session_token("some-token", "G" * 64)
    assert not verify_session_token("some-token", "a" * 63)


def test_empty_session_token_is_rejected():
    import pytest

    from app.core.security import hash_session_token, verify_session_token

    with pytest.raises(ValueError):
        hash_session_token("")

    assert not verify_session_token("", "a" * 64)


def test_empty_stored_session_hash_is_rejected():
    from app.core.security import verify_session_token

    assert not verify_session_token("some-token", "")
    assert not verify_session_token("some-token", None)
