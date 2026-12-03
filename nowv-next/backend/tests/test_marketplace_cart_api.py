from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import (
    get_current_session,
    get_marketplace_cart_service,
    require_trusted_origin,
)
from app.main import app
from app.services.marketplace_cart import (
    InvalidMarketplaceCartError,
    MarketplaceCartProductNotFoundError,
    MarketplaceCartProductUnavailableError,
    MarketplaceCartQuantityExceededError,
)


BUYER_ID = "NOWV-CART-BUYER"
PRODUCT_ID = str(uuid4())
IMAGE_ID = str(uuid4())
CART_ITEM_ID = str(uuid4())


def sample_cart():
    return {
        "cart_id": str(uuid4()),
        "status": "active",
        "created_at": "2026-12-02T00:00:00+00:00",
        "updated_at": "2026-12-02T00:00:00+00:00",
        "items": [{
            "cart_item_id": CART_ITEM_ID,
            "product_id": PRODUCT_ID,
            "quantity": 2,
            "pricing_mode": "listed",
            "created_at": "2026-12-02T00:00:00+00:00",
            "updated_at": "2026-12-02T00:00:00+00:00",
            "availability_issue": None,
            "product": {
                "product_id": PRODUCT_ID,
                "seller_id": "NOWV-SELLER001",
                "name": "Cotton fabric",
                "description": "Wholesale textile",
                "price": "25.00",
                "currency": "CNY",
                "available_quantity": 10,
                "availability_status": "in_stock",
                "images": [{
                    "image_id": IMAGE_ID,
                    "alt_text": "Fabric",
                    "display_order": 0,
                }],
                "seller": {
                    "user_id": "NOWV-SELLER001",
                    "username": "seller",
                    "display_name": "Supplier",
                    "shop_name": "Supplier Shop",
                    "shop_description": None,
                    "country": "China",
                    "city": "Guangzhou",
                },
            },
        }],
    }


class FakeCartService:
    def __init__(self):
        self.calls = []
        self.error = None
        self.cart = sample_cart()

    def _record(self, name, **kwargs):
        self.calls.append((name, kwargs))
        if self.error:
            raise self.error

    def get_cart(self, **kwargs):
        self._record("get_cart", **kwargs)
        return self.cart

    def set_item_quantity(self, **kwargs):
        self._record("set_item_quantity", **kwargs)
        self.cart["items"][0]["quantity"] = kwargs["quantity"]
        return self.cart

    def set_line_quantity(self, **kwargs):
        self._record("set_line_quantity", **kwargs)
        self.cart["items"][0]["quantity"] = kwargs["quantity"]
        return self.cart

    def remove_item(self, **kwargs):
        self._record("remove_item", **kwargs)
        self.cart["items"] = []
        return self.cart

    def clear_cart(self, **kwargs):
        self._record("clear_cart", **kwargs)
        self.cart["items"] = []
        return self.cart


@pytest.fixture
def client():
    service = FakeCartService()
    app.dependency_overrides[get_current_session] = lambda: SimpleNamespace(
        user_id=BUYER_ID
    )
    app.dependency_overrides[get_marketplace_cart_service] = lambda: service
    app.dependency_overrides[require_trusted_origin] = lambda: None

    with TestClient(app) as test_client:
        yield test_client, service

    app.dependency_overrides.clear()


def test_get_cart_uses_session_and_public_product_view(client):
    test_client, service = client
    response = test_client.get("/api/v1/marketplace/cart")

    assert response.status_code == 200
    cart = response.json()["cart"]
    assert cart["items"][0]["product"]["product_id"] == PRODUCT_ID
    assert cart["items"][0]["product"]["images"][0]["image_id"] == IMAGE_ID
    assert "storage_path" not in cart["items"][0]["product"]["images"][0]
    assert service.calls == [("get_cart", {"buyer_id": BUYER_ID})]


def test_get_empty_cart_returns_null(client):
    test_client, service = client
    service.cart = None

    response = test_client.get("/api/v1/marketplace/cart")

    assert response.status_code == 200
    assert response.json() == {"cart": None}


def test_put_cart_item_sets_quantity_from_authenticated_user(client):
    test_client, service = client
    response = test_client.put(
        f"/api/v1/marketplace/cart/items/{PRODUCT_ID}",
        json={"quantity": 4},
    )

    assert response.status_code == 200
    assert response.json()["cart"]["items"][0]["quantity"] == 4
    assert service.calls == [(
        "set_item_quantity",
        {
            "buyer_id": BUYER_ID,
            "product_id": PRODUCT_ID,
            "quantity": 4,
        },
    )]


def test_put_cart_line_sets_quantity_by_exact_cart_item_id(client):
    test_client, service = client
    response = test_client.put(
        f"/api/v1/marketplace/cart/lines/{CART_ITEM_ID}",
        json={"quantity": 6},
    )

    assert response.status_code == 200
    assert response.json()["cart"]["items"][0]["quantity"] == 6
    assert service.calls == [(
        "set_line_quantity",
        {
            "buyer_id": BUYER_ID,
            "cart_item_id": CART_ITEM_ID,
            "quantity": 6,
        },
    )]


def test_put_cart_line_rejects_invalid_uuid(client):
    test_client, service = client
    response = test_client.put(
        "/api/v1/marketplace/cart/lines/not-a-uuid",
        json={"quantity": 2},
    )

    assert response.status_code == 422
    assert service.calls == []


def test_put_cart_item_rejects_extra_fields(client):
    test_client, service = client
    response = test_client.put(
        f"/api/v1/marketplace/cart/items/{PRODUCT_ID}",
        json={"quantity": 2, "buyer_id": "ATTACKER"},
    )

    assert response.status_code == 422
    assert service.calls == []


@pytest.mark.parametrize(
    ("error", "expected_status"),
    [
        (InvalidMarketplaceCartError("Invalid quantity."), 422),
        (MarketplaceCartProductNotFoundError("Product not found."), 404),
        (MarketplaceCartProductUnavailableError("Out of stock."), 409),
        (MarketplaceCartQuantityExceededError("Too many."), 409),
    ],
)
def test_cart_api_maps_service_errors(client, error, expected_status):
    test_client, service = client
    service.error = error

    response = test_client.put(
        f"/api/v1/marketplace/cart/items/{PRODUCT_ID}",
        json={"quantity": 1},
    )

    assert response.status_code == expected_status


def test_delete_cart_item_uses_authenticated_user(client):
    test_client, service = client
    response = test_client.delete(
        f"/api/v1/marketplace/cart/items/{CART_ITEM_ID}"
    )

    assert response.status_code == 200
    assert response.json()["cart"]["items"] == []
    assert service.calls == [(
        "remove_item",
        {"buyer_id": BUYER_ID, "cart_item_id": CART_ITEM_ID},
    )]


def test_delete_cart_clears_only_authenticated_cart(client):
    test_client, service = client
    response = test_client.delete("/api/v1/marketplace/cart")

    assert response.status_code == 200
    assert response.json()["cart"]["items"] == []
    assert service.calls == [("clear_cart", {"buyer_id": BUYER_ID})]


def test_cart_api_rejects_invalid_product_uuid(client):
    test_client, service = client
    response = test_client.put(
        "/api/v1/marketplace/cart/items/not-a-uuid",
        json={"quantity": 1},
    )

    assert response.status_code == 422
    assert service.calls == []
