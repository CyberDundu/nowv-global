from __future__ import annotations

import hashlib
import secrets

from typing import Protocol

from app.services.email_delivery import EmailDeliveryService


TOKEN_TTL_SECONDS = 1800


class VerificationRepository(Protocol):
    def get_user_by_identifier(self, identifier: str) -> dict | None: ...

    def issue_email_verification(
        self,
        *,
        user_id: str,
        token_hash: str,
        ttl_seconds: int = TOKEN_TTL_SECONDS,
    ) -> bool: ...

    def consume_email_verification(self, token_hash: str) -> dict: ...


class InvalidEmailVerificationToken(Exception):
    pass


class EmailVerificationService:
    """Create, send, resend and consume single-use email verification tokens."""

    def __init__(
        self,
        repository: VerificationRepository,
        delivery: EmailDeliveryService,
    ) -> None:
        self.repository = repository
        self.delivery = delivery

    def send_for_user(self, user: dict) -> None:
        user_id = user.get("nowv_id")
        email = user.get("email")

        if not isinstance(user_id, str) or not isinstance(email, str):
            raise RuntimeError("Account email information is unavailable.")

        if user.get("email_verified_at") is not None:
            return

        token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()

        issued = self.repository.issue_email_verification(
            user_id=user_id,
            token_hash=token_hash,
            ttl_seconds=TOKEN_TTL_SECONDS,
        )

        if issued is not True:
            raise RuntimeError("Could not issue an email verification token.")

        # If delivery fails, the account remains pending. A resend request
        # can issue a replacement token and invalidate this one.
        self.delivery.send_verification_email(
            recipient=email,
            token=token,
        )

    def resend(self, email: str) -> None:
        normalized = email.strip().lower()
        user = self.repository.get_user_by_identifier(normalized)

        # Return the same result for missing and already-verified accounts.
        # This prevents the endpoint from revealing account existence.
        if user is None or user.get("email_verified_at") is not None:
            return

        self.send_for_user(user)

    def verify(self, token: str) -> str:
        if (
            not isinstance(token, str)
            or not 32 <= len(token) <= 128
        ):
            raise InvalidEmailVerificationToken

        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        result = self.repository.consume_email_verification(token_hash)

        if (
            not isinstance(result, dict)
            or result.get("verified") is not True
            or not isinstance(result.get("user_id"), str)
        ):
            raise InvalidEmailVerificationToken

        return result["user_id"]
