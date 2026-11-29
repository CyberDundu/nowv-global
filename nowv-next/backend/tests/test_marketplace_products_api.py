from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import (
    get_current_session,
    get_marketplace_product_service,
    require_trusted_origin,
)
from app.main import app
from app.services.marketplace_products import (
    InvalidMarketplaceProductError,
    MarketplaceProductAccessError,
    MarketplaceProductConflictError,
    MarketplaceProductNotFoundError,
    MarketplaceProductStorageUnavailableError,
)


USER_ID = "NOWV-SELLER123"
PRODUCT_ID = str(uuid4())
IMAGE_ID = str(uuid4())


def sample_product(**overrides):
    product = {
        "product_id": PRODUCT_ID,
        "seller_id": USER_ID,
        "name": "Cotton fabric",
        "description": "Wholesale cotton fabric",
        "price": "12.500000",
        "currency": "USD",
        "available_quantity": 100,
        "availability_status": "in_stock",
        "status": "draft",
        "created_at": "2026-11-29T00:00:00+00:00",
        "updated_at": "2026-11-29T00:00:00+00:00",
        "seller": {
            "user_id": USER_ID,
            "username": "seller",
            "display_name": "Test Seller",
            "shop_name": "Test Shop",
            "shop_description": "Wholesale textiles",
            "country": "Nigeria",
            "city": "Kano",
            "legal_name": "Private Legal Name",
            "contact_email": "private@example.com",
            "business_address": "Private address",
            "reviewer_notes": "Internal reviewer note",
        },
        "images": [
            {
                "image_id": IMAGE_ID,
                "storage_path": f"{PRODUCT_ID}/{IMAGE_ID}.webp",
                "display_order": 0,
                "alt_text": "Cotton fabric",
            }
        ],
    }
    product.update(overrides)
    return product


class FakeProductService:
    def __init__(self):
        self.product = sample_product()
        self.calls = []
        self.error = None
        self.image_content = b"webp-image-content"

    def _record(self, name, **kwargs):
        self.calls.append((name, kwargs))
        if self.error:
            raise self.error

    def list_products(self, **kwargs):
        self._record("list_products", **kwargs)
        return [self.product]

    def list_my_products(self, **kwargs):
        self._record("list_my_products", **kwargs)
        return [self.product]

    def get_product(self, **kwargs):
        self._record("get_product", **kwargs)
        return self.product

    def create_product(self, **kwargs):
        self._record("create_product", **kwargs)
        return self.product

    def update_product(self, **kwargs):
        self._record("update_product", **kwargs)
        return self.product

    def add_product_image(self, **kwargs):
        self._record(
            "add_product_image",
            product_id=kwargs["product_id"],
            seller_id=kwargs["seller_id"],
            filename=kwargs["filename"],
            content_length=len(kwargs["content"]),
            alt_text=kwargs["alt_text"],
        )
        return {
            "image_id": IMAGE_ID,
            "display_order": 0,
            "alt_text": kwargs["alt_text"],
        }

    def get_product_image_for_viewer(self, **kwargs):
        self._record("get_product_image_for_viewer", **kwargs)
        return {
            "storage_path": f"{PRODUCT_ID}/{IMAGE_ID}.webp",
        }

    def read_product_image(self, **kwargs):
        self._record("read_product_image", **kwargs)
        return self.image_content

    def delete_product_image(self, **kwargs):
        self._record("delete_product_image", **kwargs)

    def publish_product(self, **kwargs):
        self._record("publish_product", **kwargs)
        return {**self.product, "status": "active"}

    def archive_product(self, **kwargs):
        self._record("archive_product", **kwargs)
        return {**self.product, "status": "archived"}


@pytest.fixture
def client():
    service = FakeProductService()
    session = SimpleNamespace(user_id=USER_ID)

    app.dependency_overrides[get_current_session] = lambda: session
    app.dependency_overrides[get_marketplace_product_service] = lambda: service
    app.dependency_overrides[require_trusted_origin] = lambda: None

    with TestClient(app) as test_client:
        yield test_client, service

    app.dependency_overrides.clear()


def create_payload():
    return {
        "name": "Cotton fabric",
        "description": "Wholesale cotton fabric",
        "price": "12.50",
        "currency": "USD",
        "available_quantity": 100,
        "availability_status": "in_stock",
    }


def test_product_list_hides_storage_and_private_seller_fields(client):
    test_client, service = client

    response = test_client.get("/api/v1/marketplace/products")

    assert response.status_code == 200
    product = response.json()["products"][0]
    assert product["name"] == "Cotton fabric"
    assert product["images"][0]["image_id"] == IMAGE_ID
    assert "storage_path" not in product["images"][0]
    assert product["images"][0]["url"].endswith(
        f"/images/{IMAGE_ID}"
    )
    assert product["seller"]["shop_name"] == "Test Shop"
    assert "legal_name" not in product["seller"]
    assert "contact_email" not in product["seller"]
    assert "business_address" not in product["seller"]
    assert "reviewer_notes" not in product["seller"]
    assert service.calls[0][0] == "list_products"


def test_product_list_passes_filters_and_pagination(client):
    test_client, service = client

    response = test_client.get(
        "/api/v1/marketplace/products"
        "?limit=10&offset=20&q=cotton&currency=USD"
        f"&seller_id={USER_ID}"
    )

    assert response.status_code == 200
    assert service.calls[0] == (
        "list_products",
        {
            "limit": 10,
            "offset": 20,
            "query": "cotton",
            "currency": "USD",
            "seller_id": USER_ID,
        },
    )


def test_product_list_rejects_invalid_pagination(client):
    test_client, service = client

    response = test_client.get(
        "/api/v1/marketplace/products?limit=101"
    )

    assert response.status_code == 422
    assert service.calls == []


def test_create_product_uses_authenticated_seller(client):
    test_client, service = client

    response = test_client.post(
        "/api/v1/marketplace/products",
        json=create_payload(),
    )

    assert response.status_code == 201
    call_name, kwargs = service.calls[0]
    assert call_name == "create_product"
    assert kwargs["seller_id"] == USER_ID
    assert kwargs["values"]["name"] == "Cotton fabric"


def test_create_product_rejects_client_supplied_seller_id(client):
    test_client, service = client
    payload = create_payload()
    payload["seller_id"] = "NOWV-ATTACKER"

    response = test_client.post(
        "/api/v1/marketplace/products",
        json=payload,
    )

    assert response.status_code == 422
    assert service.calls == []


def test_update_product_uses_authenticated_seller(client):
    test_client, service = client

    response = test_client.patch(
        f"/api/v1/marketplace/products/{PRODUCT_ID}",
        json={"name": "Updated fabric"},
    )

    assert response.status_code == 200
    assert service.calls[0] == (
        "update_product",
        {
            "product_id": PRODUCT_ID,
            "seller_id": USER_ID,
            "values": {"name": "Updated fabric"},
        },
    )


@pytest.mark.parametrize(
    ("error", "expected_status"),
    [
        (InvalidMarketplaceProductError("Invalid product."), 422),
        (MarketplaceProductAccessError("Not an approved seller."), 403),
        (MarketplaceProductConflictError("Product conflict."), 409),
        (MarketplaceProductNotFoundError("Product not found."), 404),
        (
            MarketplaceProductStorageUnavailableError("Storage unavailable."),
            503,
        ),
    ],
)
def test_product_service_errors_map_to_http_status(
    client, error, expected_status
):
    test_client, service = client
    service.error = error

    response = test_client.get(
        f"/api/v1/marketplace/products/{PRODUCT_ID}"
    )

    assert response.status_code == expected_status


def test_upload_product_image_uses_authenticated_seller(client):
    test_client, service = client

    response = test_client.post(
        f"/api/v1/marketplace/products/{PRODUCT_ID}/images",
        files={"file": ("fabric.jpg", b"image-content", "image/jpeg")},
        data={"alt_text": "Fabric sample"},
    )

    assert response.status_code == 201
    image = response.json()["image"]
    assert image["image_id"] == IMAGE_ID
    assert "storage_path" not in image

    call_name, kwargs = service.calls[0]
    assert call_name == "add_product_image"
    assert kwargs["seller_id"] == USER_ID
    assert kwargs["filename"] == "fabric.jpg"
    assert kwargs["content_length"] == len(b"image-content")
    assert kwargs["alt_text"] == "Fabric sample"


def test_upload_product_image_rejects_files_over_five_mib(client):
    test_client, service = client

    response = test_client.post(
        f"/api/v1/marketplace/products/{PRODUCT_ID}/images",
        files={
            "file": (
                "large.jpg",
                b"x" * (5 * 1024 * 1024 + 1),
                "image/jpeg",
            )
        },
    )

    assert response.status_code == 413
    assert service.calls == []


def test_product_image_response_is_private_and_nosniff(client):
    test_client, service = client

    response = test_client.get(
        f"/api/v1/marketplace/products/{PRODUCT_ID}/images/{IMAGE_ID}"
    )

    assert response.status_code == 200
    assert response.content == service.image_content
    assert response.headers["content-type"] == "image/webp"
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert service.calls[0][0] == "get_product_image_for_viewer"
    assert service.calls[0][1]["viewer_id"] == USER_ID


def test_delete_product_image_uses_authenticated_seller(client):
    test_client, service = client

    response = test_client.delete(
        f"/api/v1/marketplace/products/{PRODUCT_ID}/images/{IMAGE_ID}"
    )

    assert response.status_code == 200
    assert response.json() == {"deleted": True}
    assert service.calls[0] == (
        "delete_product_image",
        {
            "product_id": PRODUCT_ID,
            "seller_id": USER_ID,
            "image_id": IMAGE_ID,
        },
    )


def test_publish_and_archive_use_authenticated_seller(client):
    test_client, service = client

    publish = test_client.post(
        f"/api/v1/marketplace/products/{PRODUCT_ID}/publish"
    )
    archive = test_client.post(
        f"/api/v1/marketplace/products/{PRODUCT_ID}/archive"
    )

    assert publish.status_code == 200
    assert publish.json()["product"]["status"] == "active"
    assert archive.status_code == 200
    assert archive.json()["product"]["status"] == "archived"

    assert service.calls[0] == (
        "publish_product",
        {"product_id": PRODUCT_ID, "seller_id": USER_ID},
    )
    assert service.calls[1] == (
        "archive_product",
        {"product_id": PRODUCT_ID, "seller_id": USER_ID},
    )
