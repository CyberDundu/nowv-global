from uuid import uuid4

import pytest

from app.repositories.supabase_marketplace_offers import (
    MarketplaceOfferAccessDenied,
    MarketplaceOfferConflict,
    MarketplaceOfferInvalid,
    MarketplaceOfferNotFound,
)
from app.services.marketplace_offers import (
    InvalidMarketplaceOfferError,
    MarketplaceOfferAccessError,
    MarketplaceOfferConflictError,
    MarketplaceOfferNotFoundError,
    MarketplaceOffersService,
)


CONVERSATION_ID = str(uuid4())
PRODUCT_ID = str(uuid4())
OFFER_ID = str(uuid4())
NEGOTIATION_ID = str(uuid4())


class FakeRepository:
    def __init__(self):
        self.calls = []
        self.error = None

    def _record(self, name, **kwargs):
        self.calls.append((name, kwargs))
        if self.error:
            raise self.error
        return {"ok": True}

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
        return str(uuid4())


@pytest.fixture
def service():
    repository = FakeRepository()
    return MarketplaceOffersService(repository), repository


def valid_create_terms():
    return {
        "actor_id": "NOWV-BUYER",
        "conversation_id": CONVERSATION_ID,
        "product_id": PRODUCT_ID,
        "quantity": 4,
        "unit_price": "12.50",
        "currency": "CNY",
        "note": "  Bulk order  ",
    }


def test_create_offer_normalizes_terms(service):
    offers, repository = service

    result = offers.create_offer(**valid_create_terms())

    assert result == {"ok": True}
    assert repository.calls == [(
        "create_offer",
        {
            "actor_id": "NOWV-BUYER",
            "conversation_id": CONVERSATION_ID,
            "product_id": PRODUCT_ID,
            "quantity": 4,
            "unit_price": "12.50",
            "currency": "CNY",
            "note": "Bulk order",
        },
    )]


@pytest.mark.parametrize(
    "changes",
    [
        {"quantity": 0},
        {"quantity": 10001},
        {"quantity": True},
        {"unit_price": "0"},
        {"unit_price": "-1"},
        {"unit_price": "1.1234567"},
        {"unit_price": "NaN"},
        {"unit_price": "Infinity"},
        {"currency": "cny"},
        {"currency": "CN"},
        {"currency": "USDD"},
        {"note": "x" * 501},
        {"product_id": "not-a-uuid"},
        {"conversation_id": "not-a-uuid"},
    ],
)
def test_create_offer_rejects_invalid_terms_without_repository_call(
    service, changes
):
    offers, repository = service
    terms = valid_create_terms()
    terms.update(changes)

    with pytest.raises(InvalidMarketplaceOfferError):
        offers.create_offer(**terms)

    assert repository.calls == []


def test_counteroffer_requires_valid_complete_terms(service):
    offers, repository = service

    with pytest.raises(InvalidMarketplaceOfferError):
        offers.respond_to_offer(
            actor_id="NOWV-SELLER",
            offer_id=OFFER_ID,
            action="counter",
            quantity=2,
            unit_price="10",
            currency=None,
        )

    assert repository.calls == []


def test_accept_does_not_allow_replacement_terms(service):
    offers, repository = service

    with pytest.raises(InvalidMarketplaceOfferError):
        offers.respond_to_offer(
            actor_id="NOWV-BUYER",
            offer_id=OFFER_ID,
            action="accept",
            quantity=3,
        )

    assert repository.calls == []


@pytest.mark.parametrize(
    ("repository_error", "service_error"),
    [
        (MarketplaceOfferNotFound("Missing."), MarketplaceOfferNotFoundError),
        (MarketplaceOfferAccessDenied("Denied."), MarketplaceOfferAccessError),
        (MarketplaceOfferConflict("Conflict."), MarketplaceOfferConflictError),
        (MarketplaceOfferInvalid("Invalid."), InvalidMarketplaceOfferError),
    ],
)
def test_repository_errors_are_translated(
    service, repository_error, service_error
):
    offers, repository = service
    repository.error = repository_error

    with pytest.raises(service_error):
        offers.create_offer(**valid_create_terms())


def test_add_accepted_offer_to_cart_validates_offer_id(service):
    offers, repository = service

    with pytest.raises(InvalidMarketplaceOfferError):
        offers.add_accepted_offer_to_cart(
            buyer_id="NOWV-BUYER",
            offer_id="not-a-uuid",
        )

    assert repository.calls == []
