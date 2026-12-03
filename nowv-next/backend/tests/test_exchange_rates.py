from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import (
    get_current_session,
    get_exchange_rate_service,
)
from app.main import app
from app.services.exchange_rates import (
    ExchangeRateService,
    ExchangeRateUnavailableError,
)


def rate_payload(rate=215.5):
    return {
        "base": "CNY",
        "quote": "NGN",
        "rate": rate,
        "date": "2026-11-30",
    }


def test_exchange_rate_is_cached_until_ttl_expires():
    now = [100.0]
    calls = []

    def fetcher():
        calls.append(True)
        return rate_payload()

    service = ExchangeRateService(fetcher=fetcher, clock=lambda: now[0])

    first = service.get_rate()
    now[0] += 21_599
    second = service.get_rate()

    assert first["rate"] == 215.5
    assert first["is_stale"] is False
    assert second["is_stale"] is False
    assert len(calls) == 1

    now[0] += 2
    service.get_rate()
    assert len(calls) == 2


def test_last_good_rate_is_returned_as_stale_when_refresh_fails():
    now = [100.0]
    calls = []

    def fetcher():
        calls.append(True)
        if len(calls) == 1:
            return rate_payload()
        raise RuntimeError("Provider unavailable")

    service = ExchangeRateService(fetcher=fetcher, clock=lambda: now[0])

    initial = service.get_rate()
    now[0] += 21_601
    stale = service.get_rate()

    assert initial["is_stale"] is False
    assert stale["rate"] == 215.5
    assert stale["is_stale"] is True

    service.get_rate()
    assert len(calls) == 2


def test_exchange_rate_without_cache_fails_when_provider_is_unavailable():
    service = ExchangeRateService(
        fetcher=lambda: (_ for _ in ()).throw(RuntimeError("offline")),
    )

    with pytest.raises(ExchangeRateUnavailableError):
        service.get_rate()


@pytest.mark.parametrize(
    "payload",
    [
        {**rate_payload(), "base": "USD"},
        {**rate_payload(), "quote": "USD"},
        {**rate_payload(), "rate": 0},
        {**rate_payload(), "rate": float("nan")},
        {**rate_payload(), "date": "not-a-date"},
    ],
)
def test_invalid_provider_payload_is_rejected(payload):
    service = ExchangeRateService(fetcher=lambda: payload)

    with pytest.raises(ExchangeRateUnavailableError):
        service.get_rate()


class FakeExchangeRateService:
    def __init__(self, unavailable=False):
        self.unavailable = unavailable

    def get_rate(self):
        if self.unavailable:
            raise ExchangeRateUnavailableError("offline")

        return {
            "base_currency": "CNY",
            "quote_currency": "NGN",
            "rate": 215.5,
            "rate_date": "2026-11-30",
            "updated_at": "2026-12-01T10:00:00+00:00",
            "source": "Frankfurter",
            "is_stale": False,
        }


@pytest.fixture
def exchange_rate_client():
    previous_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_current_session] = lambda: SimpleNamespace(
        user_id="NOWV-RATE1234",
    )
    service = FakeExchangeRateService()
    app.dependency_overrides[get_exchange_rate_service] = lambda: service

    try:
        with TestClient(app) as client:
            yield client, service
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous_overrides)


def test_marketplace_exchange_rate_endpoint(exchange_rate_client):
    client, _ = exchange_rate_client
    response = client.get("/api/v1/marketplace/exchange-rate")

    assert response.status_code == 200
    result = response.json()["exchange_rate"]
    assert result["base_currency"] == "CNY"
    assert result["quote_currency"] == "NGN"
    assert result["rate"] == 215.5


def test_marketplace_exchange_rate_endpoint_returns_503_when_unavailable(
    exchange_rate_client,
):
    client, service = exchange_rate_client
    service.unavailable = True

    response = client.get("/api/v1/marketplace/exchange-rate")

    assert response.status_code == 503
