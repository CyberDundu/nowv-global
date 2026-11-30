from uuid import UUID

import pytest

from app.services.marketplace_products import MarketplaceProductNotFoundError
from app.services.messaging import (
    ConversationNotFoundError,
    InvalidMessagingInputError,
    MessagingService,
)


USER_ID = "NOWV-API1234"
SELLER_ID = "NOWV-OTHER001"
CONVERSATION_ID = "5ce4a2a8-0c01-4d5a-9c93-6a237e4f0123"
PRODUCT_ID = "7f1a0ea5-1f95-4ed3-8c51-2c65383b2b91"
IMAGE_ID = "d66ef02b-d1aa-4b53-a743-6111b152834a"


def product_record():
    return {
        "product_id": PRODUCT_ID,
        "seller_id": SELLER_ID,
        "name": "Cotton fabric",
        "description": "Wholesale cotton fabric",
        "price": "12.50",
        "currency": "USD",
        "available_quantity": 25,
        "availability_status": "in_stock",
        "status": "active",
        "storage_path": "private/internal/path",
        "seller": {
            "user_id": SELLER_ID,
            "username": "seller",
            "display_name": "Seller",
            "shop_name": "Seller Shop",
            "shop_description": "Textiles",
            "country": "Nigeria",
            "city": "Lagos",
            "email": "private@example.com",
        },
        "images": [{
            "image_id": IMAGE_ID,
            "storage_path": "private/image/path",
            "mime_type": "image/webp",
            "size_bytes": 1024,
            "display_order": 0,
            "alt_text": "Cotton fabric",
        }],
    }


class FakeRepository:
    def __init__(self):
        self.conversation = {
            "direct_user_low": USER_ID,
            "direct_user_high": SELLER_ID,
        }
        self.member = True
        self.created = []

    def is_conversation_member(self, *, conversation_id, user_id):
        return (
            self.member
            and conversation_id == CONVERSATION_ID
            and user_id == USER_ID
        )

    def get_conversation(self, conversation_id):
        if conversation_id != CONVERSATION_ID:
            return None
        return self.conversation

    def create_product_share_message(
        self, *, conversation_id, sender_id, snapshot
    ):
        result = {
            "message_id": "1b753c1f-42a0-4b5c-9e1b-2a1e4c7d8901",
            "conversation_id": conversation_id,
            "sender_id": sender_id,
            "body": "Product shared",
            "message_type": "product",
            "shared_product_snapshot": snapshot,
        }
        self.created.append(result)
        return result


class FakeProductService:
    def __init__(self, product=None, error=None):
        self.product = product or product_record()
        self.error = error
        self.calls = []

    def get_product(self, *, product_id):
        self.calls.append(product_id)
        if self.error:
            raise self.error
        return self.product


@pytest.fixture
def setup():
    repository = FakeRepository()
    products = FakeProductService()
    service = MessagingService(
        repository,
        marketplace_product_service=products,
    )
    return service, repository, products


def test_product_share_creates_server_snapshot_and_excludes_private_fields(setup):
    service, repository, products = setup

    message = service.send_product_share_message(
        current_user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        product_id=PRODUCT_ID,
    )

    assert message["message_type"] == "product"
    assert message["body"] == "Product shared"
    assert products.calls == [str(UUID(PRODUCT_ID))]
    assert len(repository.created) == 1

    snapshot = message["shared_product_snapshot"]
    assert snapshot == {
        "product_id": str(UUID(PRODUCT_ID)),
        "name": "Cotton fabric",
        "description": "Wholesale cotton fabric",
        "price": "12.50",
        "currency": "USD",
        "available_quantity": 25,
        "availability_status": "in_stock",
        "images": [{
            "image_id": str(UUID(IMAGE_ID)),
            "url": (
                f"/api/v1/marketplace/products/{str(UUID(PRODUCT_ID))}"
                f"/images/{str(UUID(IMAGE_ID))}"
            ),
            "alt_text": "Cotton fabric",
            "display_order": 0,
        }],
        "seller": {
            "user_id": SELLER_ID,
            "username": "seller",
            "display_name": "Seller",
            "shop_name": "Seller Shop",
            "shop_description": "Textiles",
            "country": "Nigeria",
            "city": "Lagos",
        },
    }
    assert "storage_path" not in snapshot
    assert "email" not in snapshot["seller"]
    assert "mime_type" not in snapshot["images"][0]


def test_product_share_rejects_non_member(setup):
    service, repository, products = setup
    repository.member = False

    with pytest.raises(ConversationNotFoundError):
        service.send_product_share_message(
            current_user_id=USER_ID,
            conversation_id=CONVERSATION_ID,
            product_id=PRODUCT_ID,
        )

    assert products.calls == []
    assert repository.created == []


def test_product_share_rejects_product_owned_by_another_user(setup):
    service, repository, products = setup
    products.product["seller_id"] = "NOWV-THIRD000"

    with pytest.raises(InvalidMessagingInputError):
        service.send_product_share_message(
            current_user_id=USER_ID,
            conversation_id=CONVERSATION_ID,
            product_id=PRODUCT_ID,
        )

    assert repository.created == []


def test_product_share_rejects_unavailable_product(setup):
    repository = FakeRepository()
    products = FakeProductService(error=MarketplaceProductNotFoundError())
    service = MessagingService(
        repository,
        marketplace_product_service=products,
    )

    with pytest.raises(InvalidMessagingInputError):
        service.send_product_share_message(
            current_user_id=USER_ID,
            conversation_id=CONVERSATION_ID,
            product_id=PRODUCT_ID,
        )

    assert repository.created == []


def test_product_share_rejects_invalid_product_id(setup):
    service, repository, products = setup

    with pytest.raises(InvalidMessagingInputError):
        service.send_product_share_message(
            current_user_id=USER_ID,
            conversation_id=CONVERSATION_ID,
            product_id="not-a-uuid",
        )

    assert products.calls == []
    assert repository.created == []
