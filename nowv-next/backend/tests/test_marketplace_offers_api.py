from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import (
    get_current_session,
    get_marketplace_cart_service,
    get_marketplace_offers_service,
    require_trusted_origin,
)
from app.main import app
from app.services.marketplace_offers import (
    InvalidMarketplaceOfferError,
    MarketplaceOfferAccessError,
    MarketplaceOfferConflictError,
    MarketplaceOfferNotFoundError,
)


BUYER_ID = "NOWV-OFFER-BUYER"
SELLER_ID = "NOWV-OFFER-SELLER"
CONVERSATION_ID = str(uuid4())
PRODUCT_ID = str(uuid4())
OFFER_ID = str(uuid4())
NEGOTIATION_ID = str(uuid4())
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
            "quantity": 3,
            "pricing_mode": "negotiated",
            "marketplace_offer_id": OFFER_ID,
            "offer": {
                "offer_id": OFFER_ID,
                "quantity": 3,
                "unit_price": "21.50",
                "currency": "CNY",
                "note": "Bulk price agreed",
                "status": "accepted",
                "created_at": "2026-12-02T00:00:00+00:00",
                "responded_at": "2026-12-02T00:01:00+00:00",
            },
            "created_at": "2026-12-02T00:00:00+00:00",
            "updated_at": "2026-12-02T00:00:00+00:00",
            "availability_issue": None,
            "product": None,
        }],
    }


class FakeOffersService:
    def __init__(self):
        self.calls = []
        self.error = None
        self.result = {
            "negotiation": {"negotiation_id": NEGOTIATION_ID},
            "offer": {"offer_id": OFFER_ID, "status": "pending"},
        }

    def _record(self, name, **kwargs):
        self.calls.append((name, kwargs))
        if self.error:
            raise self.error
        return self.result

    def create_offer(self, **kwargs):
        return self._record("create_offer", **kwargs)

    def respond_to_offer(self, **kwargs):
        return self._record("respond_to_offer", **kwargs)

    def get_negotiation(self, **kwargs):
        return self._record("get_negotiation", **kwargs)

    def get_negotiation_for_offer(self, **kwargs):
        return self._record("get_negotiation_for_offer", **kwargs)

    def add_accepted_offer_to_cart(self, **kwargs):
        self._record("add_accepted_offer_to_cart", **kwargs)
        return CART_ITEM_ID


class FakeCartService:
    def __init__(self):
        self.calls = []
        self.cart = sample_cart()

    def get_cart(self, **kwargs):
        self.calls.append(("get_cart", kwargs))
        return self.cart


@pytest.fixture
def client():
    offers = FakeOffersService()
    cart = FakeCartService()

    app.dependency_overrides[get_current_session] = lambda: SimpleNamespace(
        user_id=BUYER_ID
    )
    app.dependency_overrides[get_marketplace_offers_service] = lambda: offers
    app.dependency_overrides[get_marketplace_cart_service] = lambda: cart
    app.dependency_overrides[require_trusted_origin] = lambda: None

    with TestClient(app) as test_client:
        yield test_client, offers, cart

    app.dependency_overrides.clear()


def test_create_offer_uses_authenticated_user_and_validated_terms(client):
    test_client, offers, _ = client

    response = test_client.post(
        "/api/v1/marketplace/offers",
        json={
            "conversation_id": CONVERSATION_ID,
            "product_id": PRODUCT_ID,
            "quantity": 5,
            "unit_price": "19.75",
            "currency": "CNY",
            "note": "Wholesale order",
        },
    )

    assert response.status_code == 201
    assert response.json()["offer"]["status"] == "pending"
    assert offers.calls == [(
        "create_offer",
        {
            "actor_id": BUYER_ID,
            "conversation_id": CONVERSATION_ID,
            "product_id": PRODUCT_ID,
            "quantity": 5,
            "unit_price": pytest.approx(19.75),
            "currency": "CNY",
            "note": "Wholesale order",
        },
    )]


def test_create_offer_rejects_client_supplied_actor(client):
    test_client, offers, _ = client

    response = test_client.post(
        "/api/v1/marketplace/offers",
        json={
            "actor_id": SELLER_ID,
            "conversation_id": CONVERSATION_ID,
            "product_id": PRODUCT_ID,
            "quantity": 2,
            "unit_price": "10",
            "currency": "CNY",
        },
    )

    assert response.status_code == 422
    assert offers.calls == []


def test_counteroffer_passes_terms_and_authenticated_actor(client):
    test_client, offers, _ = client

    response = test_client.post(
        f"/api/v1/marketplace/offers/{OFFER_ID}/respond",
        json={
            "action": "counter",
            "quantity": 8,
            "unit_price": "18.25",
            "currency": "CNY",
            "note": "Can you accept this quantity?",
        },
    )

    assert response.status_code == 200
    assert offers.calls[0][0] == "respond_to_offer"
    assert offers.calls[0][1]["actor_id"] == BUYER_ID
    assert offers.calls[0][1]["offer_id"] == OFFER_ID
    assert offers.calls[0][1]["action"] == "counter"
    assert offers.calls[0][1]["quantity"] == 8
    assert str(offers.calls[0][1]["unit_price"]) == "18.25"
    assert offers.calls[0][1]["currency"] == "CNY"


@pytest.mark.parametrize("action", ["accept", "reject"])
def test_accept_and_reject_send_no_replacement_terms(client, action):
    test_client, offers, _ = client

    response = test_client.post(
        f"/api/v1/marketplace/offers/{OFFER_ID}/respond",
        json={"action": action},
    )

    assert response.status_code == 200
    assert offers.calls[0][1] == {
        "actor_id": BUYER_ID,
        "offer_id": OFFER_ID,
        "action": action,
        "quantity": None,
        "unit_price": None,
        "currency": None,
        "note": None,
    }


def test_counteroffer_requires_complete_terms(client):
    test_client, offers, _ = client

    response = test_client.post(
        f"/api/v1/marketplace/offers/{OFFER_ID}/respond",
        json={"action": "counter", "quantity": 2, "unit_price": "10"},
    )

    assert response.status_code == 422
    assert offers.calls == []


def test_get_negotiation_uses_authenticated_user(client):
    test_client, offers, _ = client

    response = test_client.get(
        f"/api/v1/marketplace/negotiations/{NEGOTIATION_ID}"
    )

    assert response.status_code == 200
    assert offers.calls == [(
        "get_negotiation",
        {
            "actor_id": BUYER_ID,
            "negotiation_id": NEGOTIATION_ID,
        },
    )]


def test_get_negotiation_for_offer_uses_authenticated_user(client):
    test_client, offers, _ = client

    response = test_client.get(
        f"/api/v1/marketplace/offers/{OFFER_ID}/negotiation"
    )

    assert response.status_code == 200
    assert offers.calls == [(
        "get_negotiation_for_offer",
        {
            "actor_id": BUYER_ID,
            "offer_id": OFFER_ID,
        },
    )]


def test_add_accepted_offer_to_cart_returns_agreed_terms(client):
    test_client, offers, cart = client

    response = test_client.post(
        f"/api/v1/marketplace/offers/{OFFER_ID}/add-to-cart"
    )

    assert response.status_code == 200
    body = response.json()
    assert body["cart_item_id"] == CART_ITEM_ID

    item = body["cart"]["items"][0]
    assert item["pricing_mode"] == "negotiated"
    assert item["marketplace_offer_id"] == OFFER_ID
    assert item["offer"]["status"] == "accepted"
    assert item["offer"]["quantity"] == 3
    assert item["offer"]["unit_price"] == "21.50"
    assert item["offer"]["currency"] == "CNY"

    assert offers.calls == [(
        "add_accepted_offer_to_cart",
        {"buyer_id": BUYER_ID, "offer_id": OFFER_ID},
    )]
    assert cart.calls == [("get_cart", {"buyer_id": BUYER_ID})]


@pytest.mark.parametrize(
    ("error", "expected_status"),
    [
        (InvalidMarketplaceOfferError("Invalid terms."), 422),
        (MarketplaceOfferAccessError("Not a participant."), 403),
        (MarketplaceOfferConflictError("Offer is no longer pending."), 409),
        (MarketplaceOfferNotFoundError("Offer not found."), 404),
    ],
)
def test_offer_api_maps_service_errors(client, error, expected_status):
    test_client, offers, _ = client
    offers.error = error

    response = test_client.post(
        f"/api/v1/marketplace/offers/{OFFER_ID}/respond",
        json={"action": "accept"},
    )

    assert response.status_code == expected_status


def test_cart_view_does_not_expose_offer_for_listed_item(client):
    test_client, _, cart = client
    item = cart.cart["items"][0]
    item["pricing_mode"] = "listed"
    item["marketplace_offer_id"] = None
    item["offer"] = None

    response = test_client.get("/api/v1/marketplace/cart")

    assert response.status_code == 200
    result = response.json()["cart"]["items"][0]
    assert result["pricing_mode"] == "listed"
    assert result["marketplace_offer_id"] is None
    assert result["offer"] is None
