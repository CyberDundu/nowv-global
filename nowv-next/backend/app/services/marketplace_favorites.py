from __future__ import annotations

from typing import Protocol
from uuid import UUID

from app.repositories.supabase_marketplace_favorites import (
    MarketplaceFavoriteProductNotFound,
)
from app.services.marketplace_products import MarketplaceProductNotFoundError


class InvalidMarketplaceFavoriteError(Exception):
    pass


class MarketplaceFavoriteProductNotFoundError(Exception):
    pass


class MarketplaceFavoritesRepository(Protocol):
    def add_favorite(self, *, user_id: str, product_id: str) -> bool: ...
    def remove_favorite(self, *, user_id: str, product_id: str) -> None: ...
    def list_favorite_product_ids(
        self, *, user_id: str, limit: int, offset: int
    ) -> list[str]: ...


class MarketplaceProducts(Protocol):
    def get_product(self, *, product_id: str) -> dict: ...
    def list_products_by_ids(self, product_ids: list[str]) -> list[dict]: ...


class MarketplaceFavoritesService:
    """Account-scoped favourites that do not reserve product stock."""

    def __init__(
        self,
        repository: MarketplaceFavoritesRepository,
        products: MarketplaceProducts,
    ) -> None:
        self.repository = repository
        self.products = products

    @staticmethod
    def _clean_product_id(product_id: str) -> str:
        try:
            return str(UUID(product_id))
        except (TypeError, ValueError, AttributeError):
            raise InvalidMarketplaceFavoriteError(
                "Invalid product ID."
            ) from None

    @staticmethod
    def _validate_page(*, limit: int, offset: int) -> None:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise InvalidMarketplaceFavoriteError(
                "Favourite page size must be between 1 and 100."
            )
        if type(offset) is not int or not 0 <= offset <= 100000:
            raise InvalidMarketplaceFavoriteError(
                "Invalid favourite page offset."
            )

    def add_favorite(self, *, user_id: str, product_id: str) -> None:
        product_id = self._clean_product_id(product_id)
        try:
            self.products.get_product(product_id=product_id)
            self.repository.add_favorite(
                user_id=user_id,
                product_id=product_id,
            )
        except MarketplaceProductNotFoundError:
            raise MarketplaceFavoriteProductNotFoundError(
                "Product not found or is no longer available."
            ) from None
        except MarketplaceFavoriteProductNotFound:
            raise MarketplaceFavoriteProductNotFoundError(
                "Product not found or is no longer available."
            ) from None

    def remove_favorite(self, *, user_id: str, product_id: str) -> None:
        product_id = self._clean_product_id(product_id)
        self.repository.remove_favorite(
            user_id=user_id,
            product_id=product_id,
        )

    def list_favorites(
        self,
        *,
        user_id: str,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict]:
        self._validate_page(limit=limit, offset=offset)
        product_ids = self.repository.list_favorite_product_ids(
            user_id=user_id,
            limit=limit,
            offset=offset,
        )
        if not product_ids:
            return []

        products = self.products.list_products_by_ids(product_ids)
        by_id = {
            str(product["product_id"]): product
            for product in products
        }
        return [
            by_id[product_id]
            for product_id in product_ids
            if product_id in by_id
        ]
