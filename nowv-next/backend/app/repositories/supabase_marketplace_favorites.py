from __future__ import annotations

from typing import Any
from uuid import UUID

from postgrest import SyncPostgrestClient
from postgrest.exceptions import APIError


class MarketplaceFavoriteProductNotFound(RuntimeError):
    """The product no longer exists when a favourite is saved."""


class SupabaseMarketplaceFavoritesRepository:
    """Private database access for per-user marketplace favourites."""

    TABLE = "nowv_marketplace_favorites"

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
    def _uuid(value: str) -> str:
        try:
            return str(UUID(value))
        except (TypeError, ValueError, AttributeError):
            raise ValueError("Invalid product ID.") from None

    def add_favorite(self, *, user_id: str, product_id: str) -> bool:
        """Insert a favourite; duplicate requests are deliberately idempotent."""
        try:
            self.client.table(self.TABLE).insert({
                "user_id": user_id,
                "product_id": self._uuid(product_id),
            }).execute()
        except APIError as exc:
            if getattr(exc, "code", None) == "23505":
                return False
            if getattr(exc, "code", None) == "23503":
                raise MarketplaceFavoriteProductNotFound(
                    "Product not found."
                ) from None
            raise
        return True

    def remove_favorite(self, *, user_id: str, product_id: str) -> None:
        self.client.table(self.TABLE).delete().eq(
            "user_id", user_id
        ).eq(
            "product_id", self._uuid(product_id)
        ).execute()

    def list_favorite_product_ids(
        self,
        *,
        user_id: str,
        limit: int,
        offset: int,
    ) -> list[str]:
        rows = self._rows(
            self.client.table(self.TABLE)
            .select("product_id")
            .eq("user_id", user_id)
            .order("created_at", desc=True)
            .range(offset, offset + limit - 1)
            .execute(),
            description="marketplace favourites",
        )
        return [self._uuid(row["product_id"]) for row in rows]
