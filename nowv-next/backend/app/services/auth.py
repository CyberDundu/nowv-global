from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Protocol

from app.core.security import (
    hash_password,
    password_hash_needs_upgrade,
    verify_password,
)


USERNAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]{2,23}$")
NOWV_ID_PATTERN = re.compile(r"^NOWV-[A-Z0-9-]{1,35}$")
DUMMY_PASSWORD_HASH = hash_password(
    "NowV-Dummy-Password-Not-A-Real-Account-2026!"
)


class AuthError(Exception):
    pass


class InvalidCredentialsError(AuthError):
    pass


class LoginLockedError(AuthError):
    pass


class LoginAdmissionLimitedError(AuthError):
    def __init__(self, retry_after_seconds: int) -> None:
        self.retry_after_seconds = max(1, retry_after_seconds)
        super().__init__("Login capacity is temporarily limited.")


class LoginAdmissionUnavailableError(AuthError):
    pass


class InvalidRegistrationError(AuthError):
    pass


class UsernameUnavailableError(AuthError):
    pass


class AuthRepository(Protocol):
    def get_user_by_identifier(self, identifier: str) -> dict | None: ...
    def get_user_by_id(self, user_id: str) -> dict | None: ...
    def username_exists(self, username: str) -> bool: ...
    def create_user(self, **kwargs) -> dict: ...
    def update_password_hash(self, **kwargs) -> None: ...
    def claim_username(self, **kwargs) -> None: ...
    def is_login_locked(self, attempt_key: str) -> bool: ...
    def record_failed_login(self, attempt_key: str) -> None: ...
    def reset_login_attempts(self, attempt_key: str) -> None: ...
    def reserve_login_attempt(self, attempt_key: str) -> dict: ...
    def complete_login_attempt(
        self, reservation_id: str, *, succeeded: bool
    ) -> dict: ...
    def release_login_attempt(self, reservation_id: str) -> bool: ...


@dataclass(frozen=True)
class AuthResult:
    user_id: str
    profile: dict


class AuthService:
    """Registration, legacy-compatible login and username claiming."""

    def __init__(self, repository: AuthRepository) -> None:
        self.repository = repository

    @staticmethod
    def public_user(user: dict) -> dict:
        return {
            "username": user.get("username"),
            "display_name": user["display_name"],
            "preferred_lang": user["preferred_lang"],
        }

    @staticmethod
    def _normalize_identifier(identifier: str) -> str:
        if not isinstance(identifier, str):
            raise InvalidCredentialsError

        value = identifier.strip()
        if not value or len(value) > 40:
            raise InvalidCredentialsError

        if value.upper().startswith("NOWV-"):
            value = value.upper()
            if not NOWV_ID_PATTERN.fullmatch(value):
                raise InvalidCredentialsError
            return value

        value = value.lower()
        if not USERNAME_PATTERN.fullmatch(value):
            raise InvalidCredentialsError
        return value

    @staticmethod
    def _attempt_key(identifier: str, user: dict | None) -> str:
        # Preserve the legacy SHA-256(NOWV-ID) key for existing ID logins.
        if user is not None:
            source = user["nowv_id"].strip().upper()
        elif identifier.startswith("NOWV-"):
            source = identifier
        else:
            source = "username:" + identifier

        return hashlib.sha256(source.encode("utf-8")).hexdigest()

    def register(
        self,
        *,
        username: str,
        display_name: str,
        preferred_lang: str,
        password: str,
    ) -> AuthResult:
        username = username.strip().lower() if isinstance(username, str) else ""
        display_name = (
            display_name.strip() if isinstance(display_name, str) else ""
        )
        preferred_lang = (
            preferred_lang.strip()
            if isinstance(preferred_lang, str)
            else ""
        )

        if not USERNAME_PATTERN.fullmatch(username):
            raise InvalidRegistrationError("Invalid username.")
        if not 2 <= len(display_name) <= 40:
            raise InvalidRegistrationError("Invalid display name.")
        if not 2 <= len(preferred_lang) <= 30:
            raise InvalidRegistrationError("Invalid preferred language.")
        if not isinstance(password, str) or not 8 <= len(password) <= 128:
            raise InvalidRegistrationError("Password must be 8–128 characters.")

        if self.repository.username_exists(username):
            raise UsernameUnavailableError

        try:
            user = self.repository.create_user(
                username=username,
                display_name=display_name,
                preferred_lang=preferred_lang,
                password_hash=hash_password(password),
            )
        except Exception as exc:
            from app.repositories.supabase_auth import UsernameTakenError

            if isinstance(exc, UsernameTakenError):
                raise UsernameUnavailableError from None
            raise

        return AuthResult(
            user_id=user["nowv_id"],
            profile=self.public_user(user),
        )

    def login(self, *, identifier: str, password: str) -> AuthResult:
        normalized = self._normalize_identifier(identifier)
        user = self.repository.get_user_by_identifier(normalized)
        attempt_key = self._attempt_key(normalized, user)

        # Fast rejection before reserving capacity.
        if self.repository.is_login_locked(attempt_key):
            raise LoginLockedError

        admission = self.repository.reserve_login_attempt(attempt_key)
        if not isinstance(admission, dict):
            raise LoginAdmissionUnavailableError

        if admission.get("is_locked") is True:
            raise LoginLockedError

        if admission.get("admitted") is not True:
            raise LoginAdmissionLimitedError(
                admission.get("retry_after_seconds", 1)
                if type(admission.get("retry_after_seconds", 1)) is int
                else 1
            )

        reservation_id = admission.get("reservation_id")
        if not isinstance(reservation_id, str) or not reservation_id:
            raise LoginAdmissionUnavailableError

        completed = False
        completion_attempted = False

        def complete_attempt(*, succeeded: bool) -> None:
            nonlocal completed, completion_attempted
            completion_attempted = True

            result = self.repository.complete_login_attempt(
                reservation_id,
                succeeded=succeeded,
            )
            if not isinstance(result, dict):
                raise LoginAdmissionUnavailableError

            if result.get("completed") is not True:
                if result.get("is_locked") is True:
                    raise LoginLockedError
                raise LoginAdmissionUnavailableError

            completed = True

        try:
            stored_hash = (
                user.get("password_hash")
                if user is not None
                else None
            )

            # Always perform Argon2 verification, including unknown accounts.
            hash_to_check = stored_hash or DUMMY_PASSWORD_HASH

            def recheck_lockout() -> None:
                if self.repository.is_login_locked(attempt_key):
                    raise LoginLockedError

            def record_failure() -> None:
                complete_attempt(succeeded=False)

            def complete_success() -> None:
                complete_attempt(
                    succeeded=user is not None and bool(stored_hash)
                )

            valid = verify_password(
                password,
                hash_to_check,
                before_verify=recheck_lockout,
                on_failure=record_failure,
                on_success=complete_success,
            )

            if user is None or not stored_hash:
                raise InvalidCredentialsError

            if not valid:
                raise InvalidCredentialsError

            if password_hash_needs_upgrade(stored_hash):
                self.repository.update_password_hash(
                    user_id=user["nowv_id"],
                    old_hash=stored_hash,
                    new_hash=hash_password(password),
                )

            return AuthResult(
                user_id=user["nowv_id"],
                profile=self.public_user(user),
            )
        finally:
            if not completed and not completion_attempted:
                try:
                    self.repository.release_login_attempt(reservation_id)
                except Exception as exc:
                    raise LoginAdmissionUnavailableError from exc

    def claim_username(self, *, user_id: str, username: str) -> dict:
        username = username.strip().lower() if isinstance(username, str) else ""

        if not USERNAME_PATTERN.fullmatch(username):
            raise InvalidRegistrationError("Invalid username.")

        user = self.repository.get_user_by_id(user_id)
        if user is None:
            raise InvalidCredentialsError
        if user.get("username"):
            raise InvalidRegistrationError("This account already has a username.")

        if self.repository.username_exists(username):
            raise UsernameUnavailableError

        try:
            self.repository.claim_username(
                user_id=user_id,
                username=username,
            )
        except Exception as exc:
            from app.repositories.supabase_auth import UsernameTakenError

            if isinstance(exc, UsernameTakenError):
                raise UsernameUnavailableError from None
            raise

        updated = self.repository.get_user_by_id(user_id)
        if updated is None or updated.get("username") != username:
            raise RuntimeError("Username update was not confirmed.")

        return self.public_user(updated)
