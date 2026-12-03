from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.repositories.supabase_marketplace_orders import (
    SupabaseMarketplaceOrdersRepository,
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
                "seller": {"shop_name": "Integration Shop"},
                "created_at": "2026-12-03T00:00:00+00:00",
                "items": [
                    {
                        "order_item_id": str(uuid4()),
                        "pricing_mode": "listed",
                        "quantity": 2,
                        "unit_price": "25.00",
                        "currency": "CNY",
                        "line_total": "50.00",
                    }
                ],
            }
        ],
    }


class FakeRPC:
    def __init__(self, result):
        self.result = result

    def execute(self):
        return SimpleNamespace(data=self.result)


class FakeClient:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def rpc(self, name, params):
        self.calls.append((name, params))
        return FakeRPC(self.result)


def test_confirm_cart_calls_atomic_rpc_with_buyer_and_key():
    result = sample_result()
    client = FakeClient(result)
    repository = SupabaseMarketplaceOrdersRepository(client)

    actual = repository.confirm_cart(
        buyer_id=BUYER_ID,
        idempotency_key=IDEMPOTENCY_KEY,
    )

    assert actual == result
    assert client.calls == [
        (
            "nowv_confirm_marketplace_cart",
            {
                "p_buyer_id": BUYER_ID,
                "p_idempotency_key": IDEMPOTENCY_KEY,
            },
        )
    ]


def test_confirm_cart_normalizes_uuid_before_rpc():
    client = FakeClient(sample_result())
    repository = SupabaseMarketplaceOrdersRepository(client)

    repository.confirm_cart(
        buyer_id=BUYER_ID,
        idempotency_key=IDEMPOTENCY_KEY.upper(),
    )

    assert client.calls[0][1]["p_idempotency_key"] == IDEMPOTENCY_KEY


@pytest.mark.parametrize("invalid", ["not-a-uuid", "", None])
def test_confirm_cart_rejects_invalid_idempotency_key(invalid):
    repository = SupabaseMarketplaceOrdersRepository(FakeClient({}))

    with pytest.raises(ValueError):
        repository.confirm_cart(
            buyer_id=BUYER_ID,
            idempotency_key=invalid,
        )


def test_confirm_cart_rejects_malformed_rpc_result():
    repository = SupabaseMarketplaceOrdersRepository(FakeClient([]))

    with pytest.raises(RuntimeError):
        repository.confirm_cart(
            buyer_id=BUYER_ID,
            idempotency_key=IDEMPOTENCY_KEY,
        )


def test_confirm_cart_rejects_mismatched_idempotency_key():
    result = sample_result()
    result["idempotency_key"] = str(uuid4())
    repository = SupabaseMarketplaceOrdersRepository(FakeClient(result))

    with pytest.raises(RuntimeError):
        repository.confirm_cart(
            buyer_id=BUYER_ID,
            idempotency_key=IDEMPOTENCY_KEY,
        )
