from __future__ import annotations

from typing import Any
from uuid import UUID

from postgrest import SyncPostgrestClient
from postgrest.exceptions import APIError


class MarketplaceOfferNotFound(RuntimeError):
    pass


class MarketplaceOfferAccessDenied(RuntimeError):
    pass


class MarketplaceOfferConflict(RuntimeError):
    pass


class MarketplaceOfferInvalid(RuntimeError):
    pass


class SupabaseMarketplaceOffersRepository:
    """Database access for immutable marketplace offers and negotiations."""

    OFFERS_TABLE = "nowv_marketplace_offers"

    def __init__(self, client: SyncPostgrestClient) -> None:
        self.client = client

    @staticmethod
    def _uuid(value: str, *, description: str) -> str:
        try:
            return str(UUID(value))
        except (TypeError, ValueError, AttributeError):
            raise ValueError(f"Invalid {description}.") from None

    @staticmethod
    def _rows(response: Any, *, description: str) -> list[dict]:
        if not hasattr(response, "data"):
            raise RuntimeError("Supabase returned an invalid response.")
        data = response.data
        if not isinstance(data, list) or any(
            not isinstance(item, dict) for item in data
        ):
            raise RuntimeError(
                f"Supabase returned an invalid {description} result."
            )
        return data

    @staticmethod
    def _translate_error(exc: APIError) -> None:
        code = getattr(exc, "code", None)
        if code == "P0002":
            raise MarketplaceOfferNotFound(
                "Offer, product or negotiation not found."
            ) from None
        if code == "42501":
            raise MarketplaceOfferAccessDenied(
                "You do not have permission to perform this marketplace offer action."
            ) from None
        if code in {"P0001", "P0003", "P0004", "P0005", "23505", "23514"}:
            raise MarketplaceOfferConflict(
                getattr(exc, "message", None)
                or "The offer conflicts with the current negotiation state."
            ) from None
        if code == "22023":
            raise MarketplaceOfferInvalid(
                getattr(exc, "message", None)
                or "Invalid marketplace offer terms."
            ) from None
        raise exc

    def _rpc(self, name: str, params: dict) -> Any:
        try:
            response = self.client.rpc(name, params).execute()
        except APIError as exc:
            self._translate_error(exc)
        if not hasattr(response, "data"):
            raise RuntimeError("Supabase returned an invalid RPC response.")
        return response.data

    @staticmethod
    def _json_result(value: Any, *, description: str) -> dict:
        if not isinstance(value, dict):
            raise RuntimeError(
                f"Supabase returned an invalid {description} result."
            )
        return value

    def create_offer(
        self,
        *,
        actor_id: str,
        conversation_id: str,
        product_id: str,
        quantity: int,
        unit_price: str,
        currency: str,
        note: str | None,
    ) -> dict:
        result = self._rpc(
            "nowv_create_marketplace_offer",
            {
                "p_actor_id": actor_id,
                "p_conversation_id": self._uuid(
                    conversation_id, description="conversation ID"
                ),
                "p_product_id": self._uuid(
                    product_id, description="product ID"
                ),
                "p_quantity": quantity,
                "p_unit_price": unit_price,
                "p_currency": currency,
                "p_note": note,
            },
        )
        return self._json_result(result, description="created offer")

    def respond_to_offer(
        self,
        *,
        actor_id: str,
        offer_id: str,
        action: str,
        quantity: int | None = None,
        unit_price: str | None = None,
        currency: str | None = None,
        note: str | None = None,
    ) -> dict:
        result = self._rpc(
            "nowv_respond_marketplace_offer",
            {
                "p_actor_id": actor_id,
                "p_offer_id": self._uuid(
                    offer_id, description="offer ID"
                ),
                "p_action": action,
                "p_quantity": quantity,
                "p_unit_price": unit_price,
                "p_currency": currency,
                "p_note": note,
            },
        )
        return self._json_result(result, description="offer response")

    def get_negotiation(self, *, actor_id: str, negotiation_id: str) -> dict:
        result = self._rpc(
            "nowv_get_marketplace_negotiation",
            {
                "p_actor_id": actor_id,
                "p_negotiation_id": self._uuid(
                    negotiation_id, description="negotiation ID"
                ),
            },
        )
        return self._json_result(result, description="negotiation")

    def get_negotiation_for_offer(
        self, *, actor_id: str, offer_id: str
    ) -> dict:
        offer_id = self._uuid(offer_id, description="offer ID")
        rows = self._rows(
            self.client.table(self.OFFERS_TABLE)
            .select("negotiation_id")
            .eq("offer_id", offer_id)
            .limit(1)
            .execute(),
            description="offer lookup",
        )
        if not rows:
            raise MarketplaceOfferNotFound("Offer not found.")
        negotiation_id = rows[0].get("negotiation_id")
        if not isinstance(negotiation_id, str):
            raise RuntimeError("Supabase returned an invalid offer record.")
        return self.get_negotiation(
            actor_id=actor_id,
            negotiation_id=negotiation_id,
        )

    def add_accepted_offer_to_cart(
        self, *, buyer_id: str, offer_id: str
    ) -> str:
        result = self._rpc(
            "nowv_add_accepted_marketplace_offer_to_cart",
            {
                "p_buyer_id": buyer_id,
                "p_offer_id": self._uuid(
                    offer_id, description="offer ID"
                ),
            },
        )
        try:
            return str(UUID(str(result)))
        except (TypeError, ValueError, AttributeError):
            raise RuntimeError(
                "Supabase returned an invalid cart item ID."
            ) from None
