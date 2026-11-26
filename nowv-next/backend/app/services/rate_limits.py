from __future__ import annotations

import hashlib
import hmac
import ipaddress
from dataclasses import dataclass
from typing import Protocol


class RateLimitRepository(Protocol):
    def consume_rate_limit(
        self,
        *,
        scope: str,
        subject_hash: str,
        max_requests: int,
        window_seconds: int,
    ) -> dict: ...


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    remaining: int
    retry_after_seconds: int
    reset_at: str | None


class RateLimitService:
    LIMITS = {
        "auth_login": (30, 60),
        "auth_register": (10, 3600),
        "auth_resend_verification": (5, 3600),
        "auth_resend_email": (3, 3600),
        "auth_verify_email": (20, 3600),
    }

    def __init__(self, repository: RateLimitRepository, secret: str) -> None:
        if len(secret.encode("utf-8")) < 32:
            raise ValueError("Rate-limit HMAC secret must be at least 32 bytes.")
        self.repository = repository
        self.secret = secret.encode("utf-8")

    def identity_hash(self, client_host: str) -> str:
        host = client_host.strip()
        if not host:
            raise ValueError("Client address is unavailable.")

        try:
            identity = ipaddress.ip_address(host).compressed
        except ValueError as exc:
            raise ValueError("Client address must be a valid IP address.") from exc

        return hmac.new(
            self.secret,
            identity.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

    def check_subject(
        self,
        *,
        scope: str,
        subject: str,
    ) -> RateLimitDecision:
        """Rate-limit a normalized account subject without storing it."""
        if scope not in self.LIMITS:
            raise ValueError("Unknown rate-limit scope.")

        value = subject.strip().lower()
        if not value:
            raise ValueError("Rate-limit subject is unavailable.")

        subject_hash = hmac.new(
            self.secret,
            (scope + ":" + value).encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

        max_requests, window_seconds = self.LIMITS[scope]
        result = self.repository.consume_rate_limit(
            scope=scope,
            subject_hash=subject_hash,
            max_requests=max_requests,
            window_seconds=window_seconds,
        )

        return RateLimitDecision(
            allowed=result["allowed"],
            remaining=result["remaining"],
            retry_after_seconds=result["retry_after_seconds"],
            reset_at=result.get("reset_at"),
        )

    def check(self, *, scope: str, client_host: str) -> RateLimitDecision:
        if scope not in self.LIMITS:
            raise ValueError("Unknown rate-limit scope.")

        max_requests, window_seconds = self.LIMITS[scope]
        result = self.repository.consume_rate_limit(
            scope=scope,
            subject_hash=self.identity_hash(client_host),
            max_requests=max_requests,
            window_seconds=window_seconds,
        )

        return RateLimitDecision(
            allowed=result["allowed"],
            remaining=result["remaining"],
            retry_after_seconds=result["retry_after_seconds"],
            reset_at=result.get("reset_at"),
        )
