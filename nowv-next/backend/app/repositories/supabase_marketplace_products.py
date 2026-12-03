from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from postgrest import SyncPostgrestClient
from postgrest.exceptions import APIError


class MarketplaceProductConflict(RuntimeError):
    """A product or image conflicts with the current database state."""


class MarketplaceProductNotFound(RuntimeError):
    """A product or image does not exist or is not accessible."""


class SupabaseMarketplaceProductRepository:
    """Database access for marketplace listings and their private images."""

    PRODUCTS_TABLE = "nowv_marketplace_products"
    IMAGES_TABLE = "nowv_marketplace_product_images"
    APPLICATIONS_TABLE = "nowv_marketplace_seller_applications"
    USERS_TABLE = "nowv_users"

    PRODUCT_FIELDS = (
        "product_id,seller_id,name,description,price,currency,"
        "available_quantity,availability_status,status,created_at,updated_at"
    )
    IMAGE_FIELDS = (
        "image_id,product_id,storage_path,mime_type,size_bytes,"
        "display_order,alt_text,created_at"
    )
    PUBLIC_SHOP_FIELDS = (
        "user_id,shop_name,shop_description,country,city,status"
    )
    PUBLIC_USER_FIELDS = "nowv_id,username,display_name"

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
            parsed = UUID(value)
        except (TypeError, ValueError, AttributeError):
            raise ValueError(f"Invalid {description}.") from None
        return str(parsed)

    @staticmethod
    def _translate_write_error(exc: APIError) -> None:
        if exc.code in {"23505", "23514", "23503"}:
            raise MarketplaceProductConflict(
                "The product or image conflicts with the current listing state."
            ) from None
        if exc.code == "P0002":
            raise MarketplaceProductNotFound(
                "Product or image not found."
            ) from None
        raise exc

    def get_seller_application(self, user_id: str) -> dict | None:
        rows = self._rows(
            self.client.table(self.APPLICATIONS_TABLE)
            .select("user_id,status")
            .eq("user_id", user_id)
            .limit(1)
            .execute(),
            description="seller verification",
        )
        if len(rows) > 1:
            raise RuntimeError("Duplicate seller applications were returned.")
        return rows[0] if rows else None

    def get_public_seller(self, user_id: str) -> dict | None:
        """Return approved shop details and public profile fields only."""
        applications = self._rows(
            self.client.table(self.APPLICATIONS_TABLE)
            .select(self.PUBLIC_SHOP_FIELDS)
            .eq("user_id", user_id)
            .eq("status", "approved")
            .limit(1)
            .execute(),
            description="public seller shop",
        )
        if not applications:
            return None
        if len(applications) != 1:
            raise RuntimeError("Duplicate seller shops were returned.")

        profiles = self._rows(
            self.client.table(self.USERS_TABLE)
            .select(self.PUBLIC_USER_FIELDS)
            .eq("nowv_id", user_id)
            .limit(1)
            .execute(),
            description="public seller profile",
        )
        if len(profiles) != 1:
            return None

        application = applications[0]
        profile = profiles[0]
        return {
            "user_id": profile.get("nowv_id"),
            "username": profile.get("username"),
            "display_name": profile.get("display_name"),
            "shop_name": application.get("shop_name"),
            "shop_description": application.get("shop_description"),
            "country": application.get("country"),
            "city": application.get("city"),
        }

    def get_public_sellers(self, user_ids: list[str]) -> dict[str, dict]:
        ids = list(dict.fromkeys(user_ids))
        if not ids:
            return {}

        applications = self._rows(
            self.client.table(self.APPLICATIONS_TABLE)
            .select(self.PUBLIC_SHOP_FIELDS)
            .in_("user_id", ids)
            .eq("status", "approved")
            .execute(),
            description="public seller shops",
        )
        profiles = self._rows(
            self.client.table(self.USERS_TABLE)
            .select(self.PUBLIC_USER_FIELDS)
            .in_("nowv_id", ids)
            .execute(),
            description="public seller profiles",
        )

        profile_by_id = {
            row.get("nowv_id"): row for row in profiles
            if isinstance(row.get("nowv_id"), str)
        }
        result = {}
        for application in applications:
            user_id = application.get("user_id")
            profile = profile_by_id.get(user_id)
            if not profile:
                continue
            result[user_id] = {
                "user_id": user_id,
                "username": profile.get("username"),
                "display_name": profile.get("display_name"),
                "shop_name": application.get("shop_name"),
                "shop_description": application.get("shop_description"),
                "country": application.get("country"),
                "city": application.get("city"),
            }
        return result

    def get_product(self, product_id: str) -> dict | None:
        product_id = self._uuid(product_id, description="product ID")
        rows = self._rows(
            self.client.table(self.PRODUCTS_TABLE)
            .select(self.PRODUCT_FIELDS)
            .eq("product_id", product_id)
            .eq("status", "active")
            .limit(1)
            .execute(),
            description="product",
        )
        if len(rows) > 1:
            raise RuntimeError("Duplicate marketplace products were returned.")
        if not rows:
            return None

        product = rows[0]
        product["images"] = self.get_product_images(product_id)
        product["seller"] = self.get_public_seller(product["seller_id"])
        return product

    def list_products(
        self,
        *,
        limit: int = 20,
        offset: int = 0,
        query: str | None = None,
        currency: str | None = None,
        seller_id: str | None = None,
    ) -> list[dict]:
        request = (
            self.client.table(self.PRODUCTS_TABLE)
            .select(self.PRODUCT_FIELDS)
            .eq("status", "active")
        )
        if query:
            request = request.ilike("name", f"%{query}%")
        if currency:
            request = request.eq("currency", currency)
        if seller_id:
            request = request.eq("seller_id", seller_id)

        products = self._rows(
            request.order("created_at", desc=True)
            .range(offset, offset + limit - 1)
            .execute(),
            description="marketplace product list",
        )
        if not products:
            return []

        product_ids = [row["product_id"] for row in products]
        seller_ids = list(dict.fromkeys(row["seller_id"] for row in products))

        images = self._rows(
            self.client.table(self.IMAGES_TABLE)
            .select(self.IMAGE_FIELDS)
            .in_("product_id", product_ids)
            .order("display_order")
            .execute(),
            description="product images",
        )
        sellers = self.get_public_sellers(seller_ids)

        images_by_product: dict[str, list[dict]] = {}
        for image in images:
            images_by_product.setdefault(image["product_id"], []).append(image)

        for product in products:
            product["images"] = images_by_product.get(
                product["product_id"], []
            )
            product["seller"] = sellers.get(product["seller_id"])
        return products

    def list_products_by_ids(self, product_ids: list[str]) -> list[dict]:
        """Return active products for IDs with images and public seller details."""
        ids = list(dict.fromkeys(
            self._uuid(value, description="product ID")
            for value in product_ids
        ))
        if not ids:
            return []

        products = self._rows(
            self.client.table(self.PRODUCTS_TABLE)
            .select(self.PRODUCT_FIELDS)
            .in_("product_id", ids)
            .eq("status", "active")
            .execute(),
            description="marketplace products by ID",
        )
        if not products:
            return []

        found_ids = [row["product_id"] for row in products]
        seller_ids = list(dict.fromkeys(row["seller_id"] for row in products))
        images = self._rows(
            self.client.table(self.IMAGES_TABLE)
            .select(self.IMAGE_FIELDS)
            .in_("product_id", found_ids)
            .order("display_order")
            .execute(),
            description="product images",
        )
        sellers = self.get_public_sellers(seller_ids)

        images_by_product: dict[str, list[dict]] = {}
        for image in images:
            images_by_product.setdefault(image["product_id"], []).append(image)

        for product in products:
            product["images"] = images_by_product.get(
                product["product_id"], []
            )
            product["seller"] = sellers.get(product["seller_id"])

        return products

    def list_seller_products(
        self,
        *,
        seller_id: str,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict]:
        products = self._rows(
            self.client.table(self.PRODUCTS_TABLE)
            .select(self.PRODUCT_FIELDS)
            .eq("seller_id", seller_id)
            .order("created_at", desc=True)
            .range(offset, offset + limit - 1)
            .execute(),
            description="seller product list",
        )
        if not products:
            return []

        product_ids = [row["product_id"] for row in products]
        images = self._rows(
            self.client.table(self.IMAGES_TABLE)
            .select(self.IMAGE_FIELDS)
            .in_("product_id", product_ids)
            .order("display_order")
            .execute(),
            description="seller product images",
        )
        images_by_product: dict[str, list[dict]] = {}
        for image in images:
            images_by_product.setdefault(image["product_id"], []).append(image)

        for product in products:
            product["images"] = images_by_product.get(
                product["product_id"], []
            )
        return products

    def create_product(self, *, seller_id: str, values: dict) -> dict:
        payload = {**values, "seller_id": seller_id, "status": "draft"}
        try:
            rows = self._rows(
                self.client.table(self.PRODUCTS_TABLE)
                .insert(payload)
                .select(self.PRODUCT_FIELDS)
                .execute(),
                description="created product",
            )
        except APIError as exc:
            self._translate_write_error(exc)
        if len(rows) != 1:
            raise RuntimeError("Supabase did not confirm product creation.")
        return rows[0]

    def update_product(
        self,
        *,
        product_id: str,
        seller_id: str,
        values: dict,
    ) -> dict:
        product_id = self._uuid(product_id, description="product ID")
        payload = {
            **values,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        try:
            rows = self._rows(
                self.client.table(self.PRODUCTS_TABLE)
                .update(payload)
                .eq("product_id", product_id)
                .eq("seller_id", seller_id)
                .neq("status", "archived")
                .select(self.PRODUCT_FIELDS)
                .execute(),
                description="updated product",
            )
        except APIError as exc:
            self._translate_write_error(exc)
        if len(rows) != 1:
            raise MarketplaceProductNotFound("Product not found.")
        return rows[0]

    def set_product_status(
        self,
        *,
        product_id: str,
        seller_id: str,
        status: str,
    ) -> dict:
        product_id = self._uuid(product_id, description="product ID")
        try:
            rows = self._rows(
                self.client.table(self.PRODUCTS_TABLE)
                .update({
                    "status": status,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                })
                .eq("product_id", product_id)
                .eq("seller_id", seller_id)
                .neq("status", "archived")
                .select(self.PRODUCT_FIELDS)
                .execute(),
                description="changed product status",
            )
        except APIError as exc:
            self._translate_write_error(exc)
        if len(rows) != 1:
            raise MarketplaceProductNotFound("Product not found.")
        return rows[0]

    def get_product_images(self, product_id: str) -> list[dict]:
        product_id = self._uuid(product_id, description="product ID")
        return self._rows(
            self.client.table(self.IMAGES_TABLE)
            .select(self.IMAGE_FIELDS)
            .eq("product_id", product_id)
            .order("display_order")
            .execute(),
            description="product images",
        )

    def add_product_image(
        self,
        *,
        product_id: str,
        seller_id: str,
        image: dict,
    ) -> dict:
        product_id = self._uuid(product_id, description="product ID")
        product = self.get_owned_product(
            product_id=product_id,
            seller_id=seller_id,
        )
        if product is None:
            raise MarketplaceProductNotFound("Product not found.")

        payload = {**image, "product_id": product_id}
        try:
            rows = self._rows(
                self.client.table(self.IMAGES_TABLE)
                .insert(payload)
                .select(self.IMAGE_FIELDS)
                .execute(),
                description="created product image",
            )
        except APIError as exc:
            self._translate_write_error(exc)
        if len(rows) != 1:
            raise RuntimeError("Supabase did not confirm image creation.")
        return rows[0]

    def get_owned_product(
        self,
        *,
        product_id: str,
        seller_id: str,
    ) -> dict | None:
        product_id = self._uuid(product_id, description="product ID")
        rows = self._rows(
            self.client.table(self.PRODUCTS_TABLE)
            .select(self.PRODUCT_FIELDS)
            .eq("product_id", product_id)
            .eq("seller_id", seller_id)
            .limit(1)
            .execute(),
            description="owned product",
        )
        if len(rows) > 1:
            raise RuntimeError("Duplicate marketplace products were returned.")
        return rows[0] if rows else None

    def get_product_image(
        self,
        *,
        product_id: str,
        image_id: str,
    ) -> dict | None:
        product_id = self._uuid(product_id, description="product ID")
        image_id = self._uuid(image_id, description="image ID")
        rows = self._rows(
            self.client.table(self.IMAGES_TABLE)
            .select(self.IMAGE_FIELDS)
            .eq("product_id", product_id)
            .eq("image_id", image_id)
            .limit(1)
            .execute(),
            description="product image",
        )
        if len(rows) > 1:
            raise RuntimeError("Duplicate product images were returned.")
        return rows[0] if rows else None

    def delete_product_image(
        self,
        *,
        product_id: str,
        seller_id: str,
        image_id: str,
    ) -> dict:
        product_id = self._uuid(product_id, description="product ID")
        image_id = self._uuid(image_id, description="image ID")
        product = self.get_owned_product(
            product_id=product_id,
            seller_id=seller_id,
        )
        if product is None:
            raise MarketplaceProductNotFound("Product not found.")

        try:
            rows = self._rows(
                self.client.table(self.IMAGES_TABLE)
                .delete()
                .eq("product_id", product_id)
                .eq("image_id", image_id)
                .select(self.IMAGE_FIELDS)
                .execute(),
                description="deleted product image",
            )
        except APIError as exc:
            self._translate_write_error(exc)
        if len(rows) != 1:
            raise MarketplaceProductNotFound("Product image not found.")
        return rows[0]
