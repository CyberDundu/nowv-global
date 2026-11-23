import hashlib
import hmac
import secrets

from contextlib import contextmanager
from threading import BoundedSemaphore
from typing import Callable

from argon2 import PasswordHasher, Type
from argon2.exceptions import (
    InvalidHashError,
    VerificationError,
    VerifyMismatchError,
)


# Explicitly configure Argon2id to match the legacy default profile.
password_hasher = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=4,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)


class PasswordCapacityExceeded(RuntimeError):
    """Raised when password-processing capacity cannot be obtained."""


PASSWORD_HASH_CONCURRENCY = 2
PASSWORD_MAX_WAITERS = 8
PASSWORD_SLOT_WAIT_SECONDS = 5.0

_password_slots = BoundedSemaphore(PASSWORD_HASH_CONCURRENCY)
_password_waiters = BoundedSemaphore(PASSWORD_MAX_WAITERS)


@contextmanager
def _password_work_slot():
    acquired = _password_slots.acquire(blocking=False)

    if not acquired:
        waiting = _password_waiters.acquire(blocking=False)

        if not waiting:
            acquired = _password_slots.acquire(blocking=False)
            if not acquired:
                raise PasswordCapacityExceeded(
                    "Password processing capacity is temporarily exhausted."
                )
        else:
            try:
                acquired = _password_slots.acquire(
                    timeout=PASSWORD_SLOT_WAIT_SECONDS
                )
            finally:
                _password_waiters.release()

            if not acquired:
                raise PasswordCapacityExceeded(
                    "Password processing capacity is temporarily exhausted."
                )

    try:
        yield
    finally:
        _password_slots.release()


def hash_password(password: str) -> str:
    if not isinstance(password, str) or not password:
        raise ValueError("Password must not be empty.")

    with _password_work_slot():
        return password_hasher.hash(password)


def verify_password(
    password: str,
    stored_hash: str,
    *,
    before_verify: Callable[[], None] | None = None,
    on_failure: Callable[[], None] | None = None,
    on_success: Callable[[], None] | None = None,
) -> bool:
    callbacks_present = any(
        callback is not None
        for callback in (before_verify, on_failure, on_success)
    )

    invalid_input = (
        not isinstance(password, str)
        or not password
        or not isinstance(stored_hash, str)
        or not stored_hash
    )

    if invalid_input and not callbacks_present:
        return False

    with _password_work_slot():
        if before_verify is not None:
            before_verify()

        if invalid_input:
            if on_failure is not None:
                on_failure()
            return False

        try:
            valid = password_hasher.verify(stored_hash, password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            valid = False

        if valid:
            if on_success is not None:
                on_success()
        elif on_failure is not None:
            on_failure()

        return valid


def password_hash_needs_upgrade(stored_hash: str) -> bool:
    if not isinstance(stored_hash, str) or not stored_hash:
        return False

    try:
        return password_hasher.check_needs_rehash(stored_hash)
    except (VerificationError, InvalidHashError):
        return False


def generate_session_token() -> str:
    """Generate a cryptographically secure 32-byte session token."""
    return secrets.token_urlsafe(32)


def hash_session_token(token: str) -> str:
    """Return the lowercase SHA-256 digest of a session token."""
    if not isinstance(token, str) or not token:
        raise ValueError("Session token must not be empty.")

    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def verify_session_token(token: str, stored_hash: str) -> bool:
    """Verify a session token against its stored SHA-256 digest."""
    if not isinstance(token, str) or not token:
        return False

    if not isinstance(stored_hash, str) or len(stored_hash) != 64:
        return False

    if any(character not in "0123456789abcdef" for character in stored_hash):
        return False

    return hmac.compare_digest(
        hash_session_token(token),
        stored_hash,
    )
