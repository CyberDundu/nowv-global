from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Protocol

from app.core.security import generate_session_token, hash_session_token


@dataclass(frozen=True)
class SessionRecord:
    session_id: str
    user_id: str
    expires_at: datetime
    absolute_expires_at: datetime


@dataclass(frozen=True)
class CreatedSession:
    session_id: str
    token: str
    expires_at: datetime
    absolute_expires_at: datetime


class SessionRepository(Protocol):
    """Database operations required by the session service."""

    def create_session(
        self,
        *,
        user_id: str,
        token_hash: str,
        device_name: str | None,
        user_agent: str | None,
        created_at: datetime,
        expires_at: datetime,
        absolute_expires_at: datetime,
    ) -> str:
        ...

    def authenticate_and_renew(
        self,
        *,
        token_hash: str,
        now: datetime,
        inactivity_timeout: timedelta,
    ) -> SessionRecord | None:
        """Atomically validate and renew an active session."""
        ...

    def revoke_session(
        self,
        *,
        token_hash: str,
        revoked_at: datetime,
    ) -> bool:
        ...

    def revoke_all_sessions(
        self,
        *,
        user_id: str,
        revoked_at: datetime,
    ) -> int:
        ...


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class SessionService:
    DEVICE_NAME_MAX_LENGTH = 120
    USER_AGENT_MAX_LENGTH = 512

    def __init__(
        self,
        repository: SessionRepository,
        *,
        inactivity_timeout: timedelta,
        absolute_lifetime: timedelta,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        if inactivity_timeout <= timedelta(0):
            raise ValueError("Inactivity timeout must be positive.")

        if absolute_lifetime <= timedelta(0):
            raise ValueError("Absolute session lifetime must be positive.")

        if inactivity_timeout > absolute_lifetime:
            raise ValueError(
                "Inactivity timeout cannot exceed absolute lifetime."
            )

        self.repository = repository
        self.inactivity_timeout = inactivity_timeout
        self.absolute_lifetime = absolute_lifetime
        self.clock = clock

    def _now(self) -> datetime:
        current_time = self.clock()

        if current_time.tzinfo is None or current_time.utcoffset() is None:
            raise ValueError("Session clock must return a timezone-aware datetime.")

        return current_time.astimezone(timezone.utc)

    @staticmethod
    def _validate_user_id(user_id: str) -> str:
        if not isinstance(user_id, str) or not user_id.strip():
            raise ValueError("A valid user ID is required.")

        return user_id.strip()

    @staticmethod
    def _clean_metadata(
        value: str | None,
        *,
        max_length: int,
    ) -> str | None:
        if value is None:
            return None

        if not isinstance(value, str):
            raise ValueError("Session metadata must be text.")

        cleaned = value.strip()

        if not cleaned:
            return None

        return cleaned[:max_length]

    def create_session(
        self,
        user_id: str,
        *,
        device_name: str | None = None,
        user_agent: str | None = None,
    ) -> CreatedSession:
        user_id = self._validate_user_id(user_id)
        now = self._now()

        token = generate_session_token()
        token_hash = hash_session_token(token)

        expires_at = now + self.inactivity_timeout
        absolute_expires_at = now + self.absolute_lifetime

        session_id = self.repository.create_session(
            user_id=user_id,
            token_hash=token_hash,
            device_name=self._clean_metadata(
                device_name,
                max_length=self.DEVICE_NAME_MAX_LENGTH,
            ),
            user_agent=self._clean_metadata(
                user_agent,
                max_length=self.USER_AGENT_MAX_LENGTH,
            ),
            created_at=now,
            expires_at=expires_at,
            absolute_expires_at=absolute_expires_at,
        )

        return CreatedSession(
            session_id=session_id,
            token=token,
            expires_at=expires_at,
            absolute_expires_at=absolute_expires_at,
        )

    def authenticate_session(self, token: str) -> SessionRecord | None:
        if not isinstance(token, str) or not token:
            return None

        token_hash = hash_session_token(token)

        return self.repository.authenticate_and_renew(
            token_hash=token_hash,
            now=self._now(),
            inactivity_timeout=self.inactivity_timeout,
        )

    def revoke_current_session(self, token: str) -> bool:
        if not isinstance(token, str) or not token:
            return False

        return self.repository.revoke_session(
            token_hash=hash_session_token(token),
            revoked_at=self._now(),
        )

    def revoke_all_sessions(self, user_id: str) -> int:
        user_id = self._validate_user_id(user_id)

        return self.repository.revoke_all_sessions(
            user_id=user_id,
            revoked_at=self._now(),
        )
