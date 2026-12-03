from __future__ import annotations

from typing import Protocol
from uuid import UUID

from app.repositories.supabase_marketplace_cart import (
    MarketplaceCartProductNotFound,
    MarketplaceCartProductUnavailable,
    MarketplaceCartQuantityExceeded,
    MarketplaceCartNegotiatedTermsConflict,
)


class InvalidMarketplaceCartError(Exception):
    pass


class MarketplaceCartProductNotFoundError(Exception):
    pass


class MarketplaceCartProductUnavailableError(Exception):
    pass


class MarketplaceCartQuantityExceededError(Exception):
    pass


class MarketplaceCartNegotiatedTermsConflictError(Exception):
    pass


class MarketplaceCartRepository(Protocol):
    def set_item_quantity(
        self, *, buyer_id: str, product_id: str, quantity: int
    ) -> None: ...
    def set_line_quantity(
        self, *, buyer_id: str, cart_item_id: str, quantity: int
    ) -> None: ...
    def get_active_cart(self, *, buyer_id: str) -> dict | None: ...
    def remove_item(self, *, buyer_id: str, cart_item_id: str) -> None: ...
    def clear_cart(self, *, buyer_id: str) -> None: ...


class MarketplaceProducts(Protocol):
    def list_products_by_ids(self, product_ids: list[str]) -> list[dict]: ...


class MarketplaceCartService:
    """Persistent cart rules. Cart lines never reserve stock."""

    def __init__(
        self,
        repository: MarketplaceCartRepository,
        products: MarketplaceProducts,
    ) -> None:
        self.repository = repository
        self.products = products

    @staticmethod
    def _clean_product_id(product_id: str) -> str:
        try:
            return str(UUID(product_id))
        except (TypeError, ValueError, AttributeError):
            raise InvalidMarketplaceCartError("Invalid product ID.") from None

    @staticmethod
    def _clean_cart_item_id(cart_item_id: str) -> str:
        try:
            return str(UUID(cart_item_id))
        except (TypeError, ValueError, AttributeError):
            raise InvalidMarketplaceCartError("Invalid cart item ID.") from None

    @staticmethod
    def _clean_quantity(quantity: int) -> int:
        if type(quantity) is not int or not 1 <= quantity <= 10000:
            raise InvalidMarketplaceCartError(
                "Cart quantity must be between 1 and 10000."
            )
        return quantity

    def set_item_quantity(
        self,
        *,
        buyer_id: str,
        product_id: str,
        quantity: int,
    ) -> dict:
        product_id = self._clean_product_id(product_id)
        quantity = self._clean_quantity(quantity)
        try:
            self.repository.set_item_quantity(
                buyer_id=buyer_id,
                product_id=product_id,
                quantity=quantity,
            )
        except MarketplaceCartProductNotFound as exc:
            raise MarketplaceCartProductNotFoundError(str(exc)) from exc
        except MarketplaceCartProductUnavailable as exc:
            raise MarketplaceCartProductUnavailableError(str(exc)) from exc
        except MarketplaceCartQuantityExceeded as exc:
            raise MarketplaceCartQuantityExceededError(str(exc)) from exc
        except MarketplaceCartNegotiatedTermsConflict as exc:
            raise MarketplaceCartNegotiatedTermsConflictError(str(exc)) from exc
        return self.get_cart(buyer_id=buyer_id)

    def set_line_quantity(
        self,
        *,
        buyer_id: str,
        cart_item_id: str,
        quantity: int,
    ) -> dict:
        cart_item_id = self._clean_cart_item_id(cart_item_id)
        quantity = self._clean_quantity(quantity)
        try:
            self.repository.set_line_quantity(
                buyer_id=buyer_id,
                cart_item_id=cart_item_id,
                quantity=quantity,
            )
        except MarketplaceCartProductNotFound as exc:
            raise MarketplaceCartProductNotFoundError(str(exc)) from exc
        except MarketplaceCartProductUnavailable as exc:
            raise MarketplaceCartProductUnavailableError(str(exc)) from exc
        except MarketplaceCartQuantityExceeded as exc:
            raise MarketplaceCartQuantityExceededError(str(exc)) from exc
        except MarketplaceCartNegotiatedTermsConflict as exc:
            raise MarketplaceCartNegotiatedTermsConflictError(str(exc)) from exc
        return self.get_cart(buyer_id=buyer_id)

    def get_cart(self, *, buyer_id: str) -> dict | None:
        cart = self.repository.get_active_cart(buyer_id=buyer_id)
        if cart is None:
            return None

        product_ids = [str(item["product_id"]) for item in cart["items"]]
        products = self.products.list_products_by_ids(product_ids)
        products_by_id = {
            str(product["product_id"]): product
            for product in products
        }

        enriched_items = []
        for item in cart["items"]:
            product_id = str(item["product_id"])
            product = products_by_id.get(product_id)
            quantity = item["quantity"]
            issue = None

            if product is None:
                issue = "product_unavailable"
            elif product.get("availability_status") == "out_of_stock":
                issue = "out_of_stock"
            elif (
                product.get("availability_status") == "in_stock"
                and quantity > product.get("available_quantity", 0)
            ):
                issue = "quantity_exceeds_available"

            enriched_items.append({
                **item,
                "product_id": product_id,
                "product": product,
                "availability_issue": issue,
            })

        return {
            **cart,
            "items": enriched_items,
        }

    def remove_item(
        self,
        *,
        buyer_id: str,
        cart_item_id: str,
    ) -> dict | None:
        cart_item_id = self._clean_cart_item_id(cart_item_id)
        self.repository.remove_item(
            buyer_id=buyer_id,
            cart_item_id=cart_item_id,
        )
        return self.get_cart(buyer_id=buyer_id)

    def clear_cart(self, *, buyer_id: str) -> dict | None:
        self.repository.clear_cart(buyer_id=buyer_id)
        return self.get_cart(buyer_id=buyer_id)
