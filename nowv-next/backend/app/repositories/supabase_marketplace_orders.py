from __future__ import annotations

from typing import Any
from uuid import UUID

from postgrest import SyncPostgrestClient
from postgrest.exceptions import APIError


class MarketplaceOrderConfirmationInvalid(RuntimeError):
    pass


class MarketplaceOrderConfirmationConflict(RuntimeError):
    pass


class MarketplaceOrderConfirmationAccessDenied(RuntimeError):
    pass


class SupabaseMarketplaceOrdersRepository:
    """Database access for atomic marketplace cart confirmation."""

    FUNCTION = "nowv_confirm_marketplace_cart"

    def __init__(self, client: SyncPostgrestClient) -> None:
        self.client = client

    @staticmethod
    def _uuid(value: str, *, description: str) -> str:
        try:
            return str(UUID(value))
        except (TypeError, ValueError, AttributeError):
            raise ValueError(f"Invalid {description}.") from None

    @staticmethod
    def _translate_error(exc: APIError) -> None:
        code = getattr(exc, "code", None)

        if code == "22023":
            raise MarketplaceOrderConfirmationInvalid(
                "A valid order confirmation key is required."
            ) from None

        if code == "42501":
            raise MarketplaceOrderConfirmationAccessDenied(
                "You are not permitted to confirm this marketplace order."
            ) from None

        if code == "P0002":
            raise MarketplaceOrderConfirmationConflict(
                "The cart, a product, or a seller is no longer eligible "
                "for order confirmation."
            ) from None

        if code == "P0001":
            raise MarketplaceOrderConfirmationConflict(
                "A cart product is out of stock or the cart could not "
                "be converted."
            ) from None

        if code == "P0003":
            raise MarketplaceOrderConfirmationConflict(
                "The combined cart quantity exceeds currently available "
                "stock."
            ) from None

        if code == "P0004":
            raise MarketplaceOrderConfirmationConflict(
                "The cart is empty or an accepted negotiated offer is "
                "no longer valid."
            ) from None

        if code in {"23505", "23514"}:
            raise MarketplaceOrderConfirmationConflict(
                "The cart conflicts with the current marketplace order state."
            ) from None

        raise exc

    @staticmethod
    def _json_result(value: Any, *, idempotency_key: str) -> dict:
        if not isinstance(value, dict):
            raise RuntimeError(
                "Supabase returned an invalid order confirmation result."
            )

        required = {
            "confirmation_id",
            "idempotency_key",
            "created_at",
            "orders",
        }
        if not required.issubset(value):
            raise RuntimeError(
                "Supabase returned an incomplete order confirmation result."
            )

        try:
            UUID(str(value["confirmation_id"]))
            returned_key = UUID(str(value["idempotency_key"]))
        except (TypeError, ValueError, AttributeError):
            raise RuntimeError(
                "Supabase returned invalid order confirmation identifiers."
            ) from None

        if returned_key != UUID(idempotency_key):
            raise RuntimeError(
                "Supabase returned a mismatched order confirmation key."
            )

        orders = value["orders"]
        if not isinstance(orders, list) or not orders:
            raise RuntimeError(
                "Supabase returned an invalid order confirmation list."
            )

        for order in orders:
            if not isinstance(order, dict):
                raise RuntimeError(
                    "Supabase returned an invalid marketplace order."
                )
            if not isinstance(order.get("items"), list):
                raise RuntimeError(
                    "Supabase returned invalid marketplace order items."
                )

        return value

    def confirm_cart(
        self,
        *,
        buyer_id: str,
        idempotency_key: str,
    ) -> dict:
        if not isinstance(buyer_id, str) or not buyer_id.strip():
            raise ValueError("Invalid buyer ID.")

        key = self._uuid(
            idempotency_key,
            description="order confirmation key",
        )

        try:
            response = self.client.rpc(
                self.FUNCTION,
                {
                    "p_buyer_id": buyer_id,
                    "p_idempotency_key": key,
                },
            ).execute()
        except APIError as exc:
            self._translate_error(exc)

        if not hasattr(response, "data"):
            raise RuntimeError("Supabase returned an invalid RPC response.")

        return self._json_result(
            response.data,
            idempotency_key=key,
        )
