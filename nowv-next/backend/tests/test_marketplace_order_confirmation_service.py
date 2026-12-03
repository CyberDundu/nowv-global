from uuid import uuid4

import pytest

from app.repositories.supabase_marketplace_orders import (
    MarketplaceOrderConfirmationAccessDenied,
    MarketplaceOrderConfirmationConflict,
    MarketplaceOrderConfirmationInvalid,
)
from app.services.marketplace_orders import (
    InvalidMarketplaceOrderConfirmationError,
    MarketplaceOrderConfirmationAccessError,
    MarketplaceOrderConfirmationConflictError,
    MarketplaceOrderConfirmationService,
)


BUYER_ID = "NOWV-ORDER-BUYER"
IDEMPOTENCY_KEY = str(uuid4())


def sample_result():
    return {
        "confirmation_id": str(uuid4()),
        "idempotency_key": IDEMPOTENCY_KEY,
        "created_at": "2026-12-03T00:00:00+00:00",
        "orders": [{"order_id": str(uuid4()), "items": []}],
    }


class FakeRepository:
    def __init__(self):
        self.calls = []
        self.error = None
        self.result = sample_result()

    def confirm_cart(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.result


def test_confirm_cart_uses_authenticated_buyer_and_canonical_key():
    repository = FakeRepository()
    service = MarketplaceOrderConfirmationService(repository)

    result = service.confirm_cart(
        buyer_id=BUYER_ID,
        idempotency_key=IDEMPOTENCY_KEY.upper(),
    )

    assert result == repository.result
    assert repository.calls == [{
        "buyer_id": BUYER_ID,
        "idempotency_key": IDEMPOTENCY_KEY,
    }]


@pytest.mark.parametrize("invalid_key", ["not-a-uuid", "", None])
def test_confirm_cart_rejects_invalid_key_before_repository_call(invalid_key):
    repository = FakeRepository()
    service = MarketplaceOrderConfirmationService(repository)

    with pytest.raises(InvalidMarketplaceOrderConfirmationError):
        service.confirm_cart(
            buyer_id=BUYER_ID,
            idempotency_key=invalid_key,
        )

    assert repository.calls == []


def test_confirm_cart_rejects_missing_buyer():
    repository = FakeRepository()
    service = MarketplaceOrderConfirmationService(repository)

    with pytest.raises(InvalidMarketplaceOrderConfirmationError):
        service.confirm_cart(
            buyer_id=" ",
            idempotency_key=IDEMPOTENCY_KEY,
        )

    assert repository.calls == []


@pytest.mark.parametrize(
    ("repository_error", "service_error"),
    [
        (
            MarketplaceOrderConfirmationInvalid("Invalid request."),
            InvalidMarketplaceOrderConfirmationError,
        ),
        (
            MarketplaceOrderConfirmationConflict("Cart changed."),
            MarketplaceOrderConfirmationConflictError,
        ),
        (
            MarketplaceOrderConfirmationAccessDenied("Denied."),
            MarketplaceOrderConfirmationAccessError,
        ),
    ],
)
def test_confirm_cart_maps_repository_errors(repository_error, service_error):
    repository = FakeRepository()
    repository.error = repository_error
    service = MarketplaceOrderConfirmationService(repository)

    with pytest.raises(service_error):
        service.confirm_cart(
            buyer_id=BUYER_ID,
            idempotency_key=IDEMPOTENCY_KEY,
        )
