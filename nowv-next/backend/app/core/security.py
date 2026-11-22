import hashlib
import hmac
import secrets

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


def hash_password(password: str) -> str:
    if not isinstance(password, str) or not password:
        raise ValueError("Password must not be empty.")

    return password_hasher.hash(password)


def verify_password(password: str, stored_hash: str) -> bool:
    if not isinstance(password, str) or not password:
        return False

    if not isinstance(stored_hash, str) or not stored_hash:
        return False

    try:
        return password_hasher.verify(stored_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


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
