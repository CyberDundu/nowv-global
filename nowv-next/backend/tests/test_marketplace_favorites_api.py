from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import (
    get_current_session,
    get_marketplace_favorites_service,
    require_trusted_origin,
)
from app.main import app
from app.services.marketplace_favorites import (
    InvalidMarketplaceFavoriteError,
    MarketplaceFavoriteProductNotFoundError,
)


BUYER_ID = "NOWV-BUYER001"
PRODUCT_ID = str(uuid4())
IMAGE_ID = str(uuid4())


def sample_product():
    return {
        "product_id": PRODUCT_ID,
        "seller_id": "NOWV-SELLER001",
        "name": "Cotton fabric",
        "description": "Wholesale cotton fabric",
        "price": "12.500000",
        "currency": "CNY",
        "available_quantity": 10,
        "availability_status": "in_stock",
        "status": "active",
        "images": [{
            "image_id": IMAGE_ID,
            "alt_text": "Cotton fabric",
            "display_order": 0,
        }],
        "seller": {
            "user_id": "NOWV-SELLER001",
            "username": "supplier",
            "display_name": "Supplier",
            "shop_name": "Supplier Shop",
            "shop_description": None,
            "country": "China",
            "city": "Guangzhou",
        },
    }


class FakeFavoritesService:
    def __init__(self):
        self.calls = []
        self.error = None
        self.products = [sample_product()]

    def _record(self, name, **kwargs):
        self.calls.append((name, kwargs))
        if self.error:
            raise self.error

    def list_favorites(self, **kwargs):
        self._record("list_favorites", **kwargs)
        return self.products

    def add_favorite(self, **kwargs):
        self._record("add_favorite", **kwargs)

    def remove_favorite(self, **kwargs):
        self._record("remove_favorite", **kwargs)


@pytest.fixture
def client():
    service = FakeFavoritesService()
    app.dependency_overrides[get_current_session] = lambda: SimpleNamespace(
        user_id=BUYER_ID
    )
    app.dependency_overrides[get_marketplace_favorites_service] = lambda: service
    app.dependency_overrides[require_trusted_origin] = lambda: None

    with TestClient(app) as test_client:
        yield test_client, service

    app.dependency_overrides.clear()


def test_list_favorites_uses_session_and_existing_product_view(client):
    test_client, service = client
    response = test_client.get(
        "/api/v1/marketplace/favorites?limit=20&offset=10"
    )
    assert response.status_code == 200
    saved = response.json()["favorites"][0]
    assert saved["product_id"] == PRODUCT_ID
    assert saved["images"][0]["image_id"] == IMAGE_ID
    assert "storage_path" not in saved["images"][0]
    assert saved["seller"]["shop_name"] == "Supplier Shop"
    assert service.calls == [(
        "list_favorites",
        {"user_id": BUYER_ID, "limit": 20, "offset": 10},
    )]


def test_add_favorite_uses_authenticated_session(client):
    test_client, service = client
    response = test_client.post(
        f"/api/v1/marketplace/favorites/{PRODUCT_ID}"
    )
    assert response.status_code == 200
    assert response.json() == {"favorited": True}
    assert service.calls == [(
        "add_favorite",
        {"user_id": BUYER_ID, "product_id": PRODUCT_ID},
    )]


def test_remove_favorite_uses_authenticated_session(client):
    test_client, service = client
    response = test_client.delete(
        f"/api/v1/marketplace/favorites/{PRODUCT_ID}"
    )
    assert response.status_code == 200
    assert response.json() == {"favorited": False}
    assert service.calls == [(
        "remove_favorite",
        {"user_id": BUYER_ID, "product_id": PRODUCT_ID},
    )]


@pytest.mark.parametrize(
    ("error", "expected_status"),
    [
        (InvalidMarketplaceFavoriteError("Invalid product ID."), 422),
        (MarketplaceFavoriteProductNotFoundError("Product not found."), 404),
    ],
)
def test_favorite_api_maps_service_errors(client, error, expected_status):
    test_client, service = client
    service.error = error
    response = test_client.post(
        f"/api/v1/marketplace/favorites/{PRODUCT_ID}"
    )
    assert response.status_code == expected_status


def test_favorite_api_rejects_invalid_uuid(client):
    test_client, service = client
    response = test_client.post(
        "/api/v1/marketplace/favorites/not-a-uuid"
    )
    assert response.status_code == 422
    assert service.calls == []
