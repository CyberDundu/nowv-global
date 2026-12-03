from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Protocol
from uuid import UUID

from app.repositories.supabase_marketplace_offers import (
    MarketplaceOfferAccessDenied,
    MarketplaceOfferConflict,
    MarketplaceOfferInvalid,
    MarketplaceOfferNotFound,
)


class InvalidMarketplaceOfferError(Exception):
    pass


class MarketplaceOfferNotFoundError(Exception):
    pass


class MarketplaceOfferAccessError(Exception):
    pass


class MarketplaceOfferConflictError(Exception):
    pass


class MarketplaceOffersRepository(Protocol):
    def create_offer(self, **kwargs) -> dict: ...
    def respond_to_offer(self, **kwargs) -> dict: ...
    def get_negotiation(self, **kwargs) -> dict: ...
    def get_negotiation_for_offer(self, **kwargs) -> dict: ...
    def add_accepted_offer_to_cart(self, **kwargs) -> str: ...


class MarketplaceOffersService:
    """Validates offer inputs; the database remains the commercial authority."""

    MAX_UNIT_PRICE = Decimal("99999999999999.999999")

    def __init__(self, repository: MarketplaceOffersRepository) -> None:
        self.repository = repository

    @staticmethod
    def _clean_uuid(value: str, *, description: str) -> str:
        try:
            return str(UUID(value))
        except (TypeError, ValueError, AttributeError):
            raise InvalidMarketplaceOfferError(
                f"Invalid {description}."
            ) from None

    @staticmethod
    def _clean_quantity(value: int) -> int:
        if type(value) is not int or not 1 <= value <= 10000:
            raise InvalidMarketplaceOfferError(
                "Offer quantity must be between 1 and 10000."
            )
        return value

    @classmethod
    def _clean_unit_price(cls, value) -> str:
        if isinstance(value, bool):
            raise InvalidMarketplaceOfferError("Invalid offer unit price.")
        try:
            price = value if isinstance(value, Decimal) else Decimal(str(value))
        except (InvalidOperation, TypeError, ValueError):
            raise InvalidMarketplaceOfferError(
                "Invalid offer unit price."
            ) from None
        if (
            not price.is_finite()
            or price <= 0
            or price > cls.MAX_UNIT_PRICE
            or max(0, -price.as_tuple().exponent) > 6
        ):
            raise InvalidMarketplaceOfferError(
                "Offer unit price must be positive with at most 6 decimal places."
            )
        return format(price, "f")

    @staticmethod
    def _clean_currency(value: str) -> str:
        if not isinstance(value, str) or re.fullmatch(r"[A-Z]{3}", value) is None:
            raise InvalidMarketplaceOfferError(
                "Currency must be a three-letter uppercase code."
            )
        return value

    @staticmethod
    def _clean_note(value: str | None) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise InvalidMarketplaceOfferError("Invalid offer note.")
        note = value.strip()
        if len(note) > 500:
            raise InvalidMarketplaceOfferError(
                "Offer note must not exceed 500 characters."
            )
        return note or None

    @staticmethod
    def _translate_repository_error(operation):
        try:
            return operation()
        except MarketplaceOfferNotFound as exc:
            raise MarketplaceOfferNotFoundError(str(exc)) from None
        except MarketplaceOfferAccessDenied as exc:
            raise MarketplaceOfferAccessError(str(exc)) from None
        except MarketplaceOfferConflict as exc:
            raise MarketplaceOfferConflictError(str(exc)) from None
        except MarketplaceOfferInvalid as exc:
            raise InvalidMarketplaceOfferError(str(exc)) from None

    def create_offer(
        self,
        *,
        actor_id: str,
        conversation_id: str,
        product_id: str,
        quantity: int,
        unit_price,
        currency: str,
        note: str | None = None,
    ) -> dict:
        conversation_id = self._clean_uuid(
            conversation_id, description="conversation ID"
        )
        product_id = self._clean_uuid(product_id, description="product ID")
        quantity = self._clean_quantity(quantity)
        unit_price = self._clean_unit_price(unit_price)
        currency = self._clean_currency(currency)
        note = self._clean_note(note)
        return self._translate_repository_error(
            lambda: self.repository.create_offer(
                actor_id=actor_id,
                conversation_id=conversation_id,
                product_id=product_id,
                quantity=quantity,
                unit_price=unit_price,
                currency=currency,
                note=note,
            )
        )

    def respond_to_offer(
        self,
        *,
        actor_id: str,
        offer_id: str,
        action: str,
        quantity: int | None = None,
        unit_price=None,
        currency: str | None = None,
        note: str | None = None,
    ) -> dict:
        offer_id = self._clean_uuid(offer_id, description="offer ID")
        if action not in {"accept", "reject", "counter"}:
            raise InvalidMarketplaceOfferError("Invalid offer action.")

        if action == "counter":
            quantity = self._clean_quantity(quantity)
            unit_price = self._clean_unit_price(unit_price)
            currency = self._clean_currency(currency)
            note = self._clean_note(note)
        elif any(value is not None for value in (quantity, unit_price, currency, note)):
            raise InvalidMarketplaceOfferError(
                "Offer terms may only be supplied for a counteroffer."
            )

        return self._translate_repository_error(
            lambda: self.repository.respond_to_offer(
                actor_id=actor_id,
                offer_id=offer_id,
                action=action,
                quantity=quantity,
                unit_price=unit_price,
                currency=currency,
                note=note,
            )
        )

    def get_negotiation(
        self, *, actor_id: str, negotiation_id: str
    ) -> dict:
        negotiation_id = self._clean_uuid(
            negotiation_id, description="negotiation ID"
        )
        return self._translate_repository_error(
            lambda: self.repository.get_negotiation(
                actor_id=actor_id,
                negotiation_id=negotiation_id,
            )
        )

    def get_negotiation_for_offer(
        self, *, actor_id: str, offer_id: str
    ) -> dict:
        offer_id = self._clean_uuid(offer_id, description="offer ID")
        return self._translate_repository_error(
            lambda: self.repository.get_negotiation_for_offer(
                actor_id=actor_id,
                offer_id=offer_id,
            )
        )

    def add_accepted_offer_to_cart(
        self, *, buyer_id: str, offer_id: str
    ) -> str:
        offer_id = self._clean_uuid(offer_id, description="offer ID")
        return self._translate_repository_error(
            lambda: self.repository.add_accepted_offer_to_cart(
                buyer_id=buyer_id,
                offer_id=offer_id,
            )
        )
