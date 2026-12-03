from __future__ import annotations

from typing import Protocol
from uuid import UUID

from app.repositories.supabase_marketplace_orders import (
    MarketplaceOrderConfirmationAccessDenied,
    MarketplaceOrderConfirmationConflict,
    MarketplaceOrderConfirmationInvalid,
)


class InvalidMarketplaceOrderConfirmationError(Exception):
    pass


class MarketplaceOrderConfirmationConflictError(Exception):
    pass


class MarketplaceOrderConfirmationAccessError(Exception):
    pass


class MarketplaceOrdersRepository(Protocol):
    def confirm_cart(
        self,
        *,
        buyer_id: str,
        idempotency_key: str,
    ) -> dict: ...


class MarketplaceOrderConfirmationService:
    """Coordinates atomic buyer confirmation of the active cart."""

    def __init__(self, repository: MarketplaceOrdersRepository) -> None:
        self.repository = repository

    def confirm_cart(
        self,
        *,
        buyer_id: str,
        idempotency_key: str,
    ) -> dict:
        if not isinstance(buyer_id, str) or not buyer_id.strip():
            raise InvalidMarketplaceOrderConfirmationError(
                "A valid buyer session is required."
            )

        try:
            key = str(UUID(idempotency_key))
        except (TypeError, ValueError, AttributeError):
            raise InvalidMarketplaceOrderConfirmationError(
                "A valid order confirmation UUID is required."
            ) from None

        try:
            return self.repository.confirm_cart(
                buyer_id=buyer_id,
                idempotency_key=key,
            )
        except MarketplaceOrderConfirmationInvalid as exc:
            raise InvalidMarketplaceOrderConfirmationError(str(exc)) from exc
        except MarketplaceOrderConfirmationConflict as exc:
            raise MarketplaceOrderConfirmationConflictError(str(exc)) from exc
        except MarketplaceOrderConfirmationAccessDenied as exc:
            raise MarketplaceOrderConfirmationAccessError(str(exc)) from exc
