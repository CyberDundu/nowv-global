from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import (
    get_current_session,
    get_marketplace_order_confirmation_service,
    require_trusted_origin,
)
from app.main import app
from app.services.marketplace_orders import (
    InvalidMarketplaceOrderConfirmationError,
    MarketplaceOrderConfirmationAccessError,
    MarketplaceOrderConfirmationConflictError,
)


BUYER_ID = "NOWV-ORDER-BUYER"
IDEMPOTENCY_KEY = str(uuid4())


def sample_result():
    return {
        "confirmation_id": str(uuid4()),
        "idempotency_key": IDEMPOTENCY_KEY,
        "created_at": "2026-12-03T00:00:00+00:00",
        "orders": [
            {
                "order_id": str(uuid4()),
                "buyer_id": BUYER_ID,
                "seller_id": "NOWV-ORDER-SELLER",
                "currency": "CNY",
                "status": "confirmed",
                "subtotal": "50.00",
                "item_count": 1,
                "seller": {"shop_name": "Supplier Shop"},
                "created_at": "2026-12-03T00:00:00+00:00",
                "items": [],
            }
        ],
    }


class FakeOrderConfirmationService:
    def __init__(self):
        self.calls = []
        self.error = None
        self.result = sample_result()

    def confirm_cart(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.result


@pytest.fixture
def client():
    service = FakeOrderConfirmationService()
    app.dependency_overrides[get_current_session] = lambda: SimpleNamespace(
        user_id=BUYER_ID
    )
    app.dependency_overrides[
        get_marketplace_order_confirmation_service
    ] = lambda: service
    app.dependency_overrides[require_trusted_origin] = lambda: None

    with TestClient(app) as test_client:
        yield test_client, service

    app.dependency_overrides.clear()


def test_confirm_cart_uses_authenticated_buyer_and_returns_confirmation(client):
    test_client, service = client

    response = test_client.post(
        "/api/v1/marketplace/cart/confirm",
        json={"idempotency_key": IDEMPOTENCY_KEY},
    )

    assert response.status_code == 200
    assert response.json()["confirmation"] == service.result
    assert service.calls == [{
        "buyer_id": BUYER_ID,
        "idempotency_key": IDEMPOTENCY_KEY,
    }]


def test_confirm_cart_rejects_invalid_uuid(client):
    test_client, service = client

    response = test_client.post(
        "/api/v1/marketplace/cart/confirm",
        json={"idempotency_key": "not-a-uuid"},
    )

    assert response.status_code == 422
    assert service.calls == []


def test_confirm_cart_rejects_extra_buyer_id_field(client):
    test_client, service = client

    response = test_client.post(
        "/api/v1/marketplace/cart/confirm",
        json={
            "idempotency_key": IDEMPOTENCY_KEY,
            "buyer_id": "NOWV-ATTACKER",
        },
    )

    assert response.status_code == 422
    assert service.calls == []


@pytest.mark.parametrize(
    ("error", "expected_status"),
    [
        (InvalidMarketplaceOrderConfirmationError("Invalid key."), 422),
        (MarketplaceOrderConfirmationConflictError("Cart is empty."), 409),
        (MarketplaceOrderConfirmationAccessError("Denied."), 403),
    ],
)
def test_confirm_cart_maps_service_errors(client, error, expected_status):
    test_client, service = client
    service.error = error

    response = test_client.post(
        "/api/v1/marketplace/cart/confirm",
        json={"idempotency_key": IDEMPOTENCY_KEY},
    )

    assert response.status_code == expected_status
