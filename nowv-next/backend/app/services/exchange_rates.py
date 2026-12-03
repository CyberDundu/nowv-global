from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable, Mapping
from datetime import date, datetime, timezone

import httpx


FRANKFURTER_URL = "https://api.frankfurter.dev/v2/rate/CNY/NGN"
CACHE_SECONDS = 6 * 60 * 60
RETRY_SECONDS = 5 * 60


class ExchangeRateUnavailableError(RuntimeError):
    """No valid exchange rate is currently available."""


class ExchangeRateService:
    def __init__(
        self,
        *,
        fetcher: Callable[[], Mapping[str, object]] | None = None,
        ttl_seconds: int = CACHE_SECONDS,
        retry_seconds: int = RETRY_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._fetcher = fetcher or self._fetch_from_provider
        self._ttl_seconds = ttl_seconds
        self._retry_seconds = retry_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._cached: dict[str, object] | None = None
        self._refresh_at = 0.0
        self._retry_at = 0.0

    @staticmethod
    def _fetch_from_provider() -> Mapping[str, object]:
        response = httpx.get(FRANKFURTER_URL, timeout=8.0)
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, Mapping):
            raise ValueError("Unexpected exchange-rate response.")
        return payload

    @staticmethod
    def _validate(payload: Mapping[str, object]) -> dict[str, object]:
        base = payload.get("base")
        quote = payload.get("quote")

        if not isinstance(base, str) or base.upper() != "CNY":
            raise ValueError("Unexpected base currency.")

        if not isinstance(quote, str) or quote.upper() != "NGN":
            raise ValueError("Unexpected quote currency.")

        raw_rate = payload.get("rate")
        if isinstance(raw_rate, bool):
            raise ValueError("Invalid exchange rate.")

        try:
            rate = float(raw_rate)
        except (TypeError, ValueError) as exc:
            raise ValueError("Invalid exchange rate.") from exc

        if not math.isfinite(rate) or rate <= 0:
            raise ValueError("Invalid exchange rate.")

        raw_date = payload.get("date")
        if not isinstance(raw_date, str):
            raise ValueError("Invalid exchange-rate date.")

        rate_date = date.fromisoformat(raw_date).isoformat()

        return {
            "base_currency": "CNY",
            "quote_currency": "NGN",
            "rate": rate,
            "rate_date": rate_date,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "source": "Frankfurter",
        }

    def get_rate(self) -> dict[str, object]:
        with self._lock:
            now = self._clock()

            if self._cached is not None and now < self._refresh_at:
                return {**self._cached, "is_stale": False}

            if self._cached is not None and now < self._retry_at:
                return {**self._cached, "is_stale": True}

            try:
                payload = self._fetcher()
                if not isinstance(payload, Mapping):
                    raise ValueError("Unexpected exchange-rate response.")
                snapshot = self._validate(payload)
            except Exception as exc:
                self._retry_at = now + self._retry_seconds
                if self._cached is not None:
                    return {**self._cached, "is_stale": True}
                raise ExchangeRateUnavailableError(
                    "No valid CNY/NGN exchange rate is available."
                ) from exc

            self._cached = snapshot
            self._refresh_at = now + self._ttl_seconds
            self._retry_at = 0.0
            return {**snapshot, "is_stale": False}
