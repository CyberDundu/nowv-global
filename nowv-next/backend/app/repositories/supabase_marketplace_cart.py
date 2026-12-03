from __future__ import annotations

from typing import Any
from uuid import UUID

from postgrest import SyncPostgrestClient
from postgrest.exceptions import APIError


class MarketplaceCartProductNotFound(RuntimeError):
    pass


class MarketplaceCartProductUnavailable(RuntimeError):
    pass


class MarketplaceCartQuantityExceeded(RuntimeError):
    pass


class MarketplaceCartNegotiatedTermsConflict(RuntimeError):
    pass


class SupabaseMarketplaceCartRepository:
    """Database access for persistent, account-scoped marketplace carts."""

    CARTS_TABLE = "nowv_carts"
    ITEMS_TABLE = "nowv_cart_items"
    OFFERS_TABLE = "nowv_marketplace_offers"

    def __init__(self, client: SyncPostgrestClient) -> None:
        self.client = client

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
    def _uuid(value: str, *, description: str) -> str:
        try:
            return str(UUID(value))
        except (TypeError, ValueError, AttributeError):
            raise ValueError(f"Invalid {description}.") from None

    @staticmethod
    def _translate_rpc_error(exc: APIError) -> None:
        code = getattr(exc, "code", None)
        if code == "P0002":
            raise MarketplaceCartProductNotFound(
                "Product not found or is no longer active."
            ) from None
        if code == "P0001":
            raise MarketplaceCartProductUnavailable(
                "This product is currently out of stock."
            ) from None
        if code == "P0003":
            raise MarketplaceCartQuantityExceeded(
                "Requested quantity exceeds available stock."
            ) from None
        if code == "P0004":
            raise MarketplaceCartNegotiatedTermsConflict(
                "Accepted negotiated cart terms cannot be changed."
            ) from None
        if code == "22023":
            raise ValueError("Cart quantity must be between 1 and 10000.") from None
        raise exc

    def set_item_quantity(
        self,
        *,
        buyer_id: str,
        product_id: str,
        quantity: int,
    ) -> None:
        product_id = self._uuid(product_id, description="product ID")
        try:
            self.client.rpc(
                "nowv_set_marketplace_cart_item",
                {
                    "p_buyer_id": buyer_id,
                    "p_product_id": product_id,
                    "p_quantity": quantity,
                },
            ).execute()
        except APIError as exc:
            self._translate_rpc_error(exc)

    def set_line_quantity(
        self,
        *,
        buyer_id: str,
        cart_item_id: str,
        quantity: int,
    ) -> None:
        cart_item_id = self._uuid(
            cart_item_id, description="cart item ID"
        )
        try:
            self.client.rpc(
                "nowv_set_marketplace_cart_line_quantity",
                {
                    "p_buyer_id": buyer_id,
                    "p_cart_item_id": cart_item_id,
                    "p_quantity": quantity,
                },
            ).execute()
        except APIError as exc:
            self._translate_rpc_error(exc)

    def get_active_cart(self, *, buyer_id: str) -> dict | None:
        carts = self._rows(
            self.client.table(self.CARTS_TABLE)
            .select("cart_id,buyer_id,status,created_at,updated_at")
            .eq("buyer_id", buyer_id)
            .eq("status", "active")
            .limit(1)
            .execute(),
            description="active buyer cart",
        )
        if len(carts) > 1:
            raise RuntimeError("Multiple active carts were returned.")
        if not carts:
            return None

        cart = carts[0]
        cart_id = str(cart["cart_id"])
        items = self._rows(
            self.client.table(self.ITEMS_TABLE)
            .select(
                "cart_item_id,cart_id,product_id,quantity,pricing_mode,"
                "marketplace_offer_id,created_at,updated_at"
            )
            .eq("cart_id", cart_id)
            .order("created_at")
            .execute(),
            description="cart items",
        )
        offer_ids = list(dict.fromkeys(
            str(item["marketplace_offer_id"])
            for item in items
            if item.get("marketplace_offer_id") is not None
        ))
        offers_by_id = {}
        if offer_ids:
            offer_rows = self._rows(
                self.client.table(self.OFFERS_TABLE)
                .select(
                    "offer_id,quantity,unit_price,currency,note,status,"
                    "created_at,responded_at"
                )
                .in_("offer_id", offer_ids)
                .execute(),
                description="accepted cart offers",
            )
            offers_by_id = {
                str(offer["offer_id"]): offer
                for offer in offer_rows
            }

        for item in items:
            offer_id = item.get("marketplace_offer_id")
            item["marketplace_offer_id"] = (
                str(offer_id) if offer_id is not None else None
            )
            item["offer"] = (
                offers_by_id.get(str(offer_id))
                if offer_id is not None else None
            )
            if offer_id is not None and (
                item["offer"] is None
                or item["offer"].get("status") != "accepted"
            ):
                raise RuntimeError(
                    "Supabase returned an invalid negotiated cart offer."
                )

        cart["cart_id"] = cart_id
        cart["items"] = items
        return cart

    def remove_item(
        self,
        *,
        buyer_id: str,
        cart_item_id: str,
    ) -> None:
        cart_item_id = self._uuid(
            cart_item_id, description="cart item ID"
        )
        self.client.rpc(
            "nowv_remove_marketplace_cart_item",
            {
                "p_buyer_id": buyer_id,
                "p_cart_item_id": cart_item_id,
            },
        ).execute()

    def clear_cart(self, *, buyer_id: str) -> None:
        self.client.rpc(
            "nowv_clear_marketplace_cart",
            {
                "p_buyer_id": buyer_id,
            },
        ).execute()
