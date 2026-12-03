from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.repositories.supabase_marketplace_offers import (
    SupabaseMarketplaceOffersRepository,
)


CONVERSATION_ID = str(uuid4())
PRODUCT_ID = str(uuid4())
OFFER_ID = str(uuid4())
NEGOTIATION_ID = str(uuid4())
CART_ITEM_ID = str(uuid4())


class FakeQuery:
    def __init__(self, response):
        self.response = response
        self.operations = []

    def select(self, fields):
        self.operations.append(("select", fields))
        return self

    def eq(self, field, value):
        self.operations.append(("eq", field, value))
        return self

    def limit(self, value):
        self.operations.append(("limit", value))
        return self

    def execute(self):
        return self.response


class FakeClient:
    def __init__(self):
        self.rpc_calls = []
        self.rpc_result = {"ok": True}
        self.table_result = SimpleNamespace(data=[{
            "negotiation_id": NEGOTIATION_ID,
        }])
        self.query = None

    def rpc(self, name, params):
        self.rpc_calls.append((name, params))
        return SimpleNamespace(
            execute=lambda: SimpleNamespace(data=self.rpc_result)
        )

    def table(self, name):
        assert name == "nowv_marketplace_offers"
        self.query = FakeQuery(self.table_result)
        return self.query


@pytest.fixture
def repository():
    client = FakeClient()
    return SupabaseMarketplaceOffersRepository(client), client


def test_create_offer_calls_expected_rpc(repository):
    offers, client = repository

    result = offers.create_offer(
        actor_id="NOWV-BUYER",
        conversation_id=CONVERSATION_ID,
        product_id=PRODUCT_ID,
        quantity=5,
        unit_price="20.25",
        currency="CNY",
        note="Bulk",
    )

    assert result == {"ok": True}
    assert client.rpc_calls == [(
        "nowv_create_marketplace_offer",
        {
            "p_actor_id": "NOWV-BUYER",
            "p_conversation_id": CONVERSATION_ID,
            "p_product_id": PRODUCT_ID,
            "p_quantity": 5,
            "p_unit_price": "20.25",
            "p_currency": "CNY",
            "p_note": "Bulk",
        },
    )]


def test_respond_offer_calls_expected_rpc(repository):
    offers, client = repository

    offers.respond_to_offer(
        actor_id="NOWV-SELLER",
        offer_id=OFFER_ID,
        action="counter",
        quantity=8,
        unit_price="18.75",
        currency="CNY",
        note="Counter",
    )

    assert client.rpc_calls == [(
        "nowv_respond_marketplace_offer",
        {
            "p_actor_id": "NOWV-SELLER",
            "p_offer_id": OFFER_ID,
            "p_action": "counter",
            "p_quantity": 8,
            "p_unit_price": "18.75",
            "p_currency": "CNY",
            "p_note": "Counter",
        },
    )]


def test_get_negotiation_calls_expected_rpc(repository):
    offers, client = repository

    offers.get_negotiation(
        actor_id="NOWV-BUYER",
        negotiation_id=NEGOTIATION_ID,
    )

    assert client.rpc_calls == [(
        "nowv_get_marketplace_negotiation",
        {
            "p_actor_id": "NOWV-BUYER",
            "p_negotiation_id": NEGOTIATION_ID,
        },
    )]


def test_get_negotiation_for_offer_looks_up_thread_then_uses_rpc(repository):
    offers, client = repository

    result = offers.get_negotiation_for_offer(
        actor_id="NOWV-BUYER",
        offer_id=OFFER_ID,
    )

    assert result == {"ok": True}
    assert client.query.operations == [
        ("select", "negotiation_id"),
        ("eq", "offer_id", OFFER_ID),
        ("limit", 1),
    ]
    assert client.rpc_calls == [(
        "nowv_get_marketplace_negotiation",
        {
            "p_actor_id": "NOWV-BUYER",
            "p_negotiation_id": NEGOTIATION_ID,
        },
    )]


def test_missing_offer_does_not_call_negotiation_rpc(repository):
    offers, client = repository
    client.table_result = SimpleNamespace(data=[])

    from app.repositories.supabase_marketplace_offers import (
        MarketplaceOfferNotFound,
    )

    with pytest.raises(MarketplaceOfferNotFound):
        offers.get_negotiation_for_offer(
            actor_id="NOWV-BUYER",
            offer_id=OFFER_ID,
        )

    assert client.rpc_calls == []


def test_add_accepted_offer_to_cart_calls_rpc_and_returns_uuid(repository):
    offers, client = repository
    client.rpc_result = CART_ITEM_ID

    result = offers.add_accepted_offer_to_cart(
        buyer_id="NOWV-BUYER",
        offer_id=OFFER_ID,
    )

    assert result == CART_ITEM_ID
    assert client.rpc_calls == [(
        "nowv_add_accepted_marketplace_offer_to_cart",
        {
            "p_buyer_id": "NOWV-BUYER",
            "p_offer_id": OFFER_ID,
        },
    )]


def test_invalid_rpc_cart_item_id_is_rejected(repository):
    offers, client = repository
    client.rpc_result = "not-a-uuid"

    with pytest.raises(RuntimeError, match="invalid cart item ID"):
        offers.add_accepted_offer_to_cart(
            buyer_id="NOWV-BUYER",
            offer_id=OFFER_ID,
        )


def test_invalid_offer_uuid_is_rejected_before_rpc(repository):
    offers, client = repository

    with pytest.raises(ValueError, match="Invalid offer ID"):
        offers.respond_to_offer(
            actor_id="NOWV-BUYER",
            offer_id="bad-id",
            action="accept",
        )

    assert client.rpc_calls == []
