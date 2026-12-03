from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, Protocol
from uuid import uuid4

from app.repositories.supabase_marketplace_products import (
    MarketplaceProductConflict,
    MarketplaceProductNotFound,
)
from app.services.product_image_storage import (
    ProductImageStorageError,
    normalize_product_image,
)


class MarketplaceProductError(Exception):
    """Base class for expected marketplace product errors."""


class InvalidMarketplaceProductError(MarketplaceProductError):
    pass


class MarketplaceProductAccessError(MarketplaceProductError):
    pass


class MarketplaceProductConflictError(MarketplaceProductError):
    pass


class MarketplaceProductNotFoundError(MarketplaceProductError):
    pass


class MarketplaceProductStorageUnavailableError(MarketplaceProductError):
    pass


class MarketplaceProductRepository(Protocol):
    def get_seller_application(self, user_id: str) -> dict | None: ...
    def get_product(self, product_id: str) -> dict | None: ...
    def list_products(self, **kwargs: Any) -> list[dict]: ...
    def list_seller_products(self, **kwargs: Any) -> list[dict]: ...
    def list_products_by_ids(self, product_ids: list[str]) -> list[dict]: ...
    def create_product(self, *, seller_id: str, values: dict) -> dict: ...
    def update_product(self, **kwargs: Any) -> dict: ...
    def set_product_status(self, **kwargs: Any) -> dict: ...
    def get_product_images(self, product_id: str) -> list[dict]: ...
    def add_product_image(self, **kwargs: Any) -> dict: ...
    def get_owned_product(self, **kwargs: Any) -> dict | None: ...
    def get_product_image(self, **kwargs: Any) -> dict | None: ...
    def delete_product_image(self, **kwargs: Any) -> dict: ...


class ProductImageStorage(Protocol):
    def save(self, storage_path: str, content: bytes) -> None: ...
    def read(self, storage_path: str) -> bytes: ...
    def delete(self, storage_path: str) -> None: ...


class MarketplaceProductService:
    """Marketplace listing rules and private product-image lifecycle."""

    MAX_IMAGES_PER_PRODUCT = 8

    def __init__(
        self,
        repository: MarketplaceProductRepository,
        image_storage: ProductImageStorage,
    ) -> None:
        self.repository = repository
        self.image_storage = image_storage

    @staticmethod
    def _clean_values(values: dict) -> dict:
        cleaned = dict(values)

        for key in ("name", "description", "currency"):
            value = cleaned.get(key)
            if isinstance(value, str):
                value = value.strip()
                cleaned[key] = value or (None if key == "description" else "")

        name = cleaned.get("name")
        if not isinstance(name, str) or not 1 <= len(name) <= 160:
            raise InvalidMarketplaceProductError(
                "Product name must contain between 1 and 160 characters."
            )

        description = cleaned.get("description")
        if description is not None and (
            not isinstance(description, str) or len(description) > 4000
        ):
            raise InvalidMarketplaceProductError(
                "Product description must not exceed 4000 characters."
            )

        raw_price = cleaned.get("price")
        if isinstance(raw_price, bool):
            raise InvalidMarketplaceProductError("Product price must be positive.")
        try:
            price = Decimal(str(raw_price))
        except (InvalidOperation, TypeError, ValueError):
            raise InvalidMarketplaceProductError(
                "Product price must be a valid positive amount."
            ) from None
        if not price.is_finite() or price <= 0 or price.as_tuple().exponent < -6:
            raise InvalidMarketplaceProductError(
                "Product price must be positive with at most six decimal places."
            )
        if price.adjusted() > 13:
            raise InvalidMarketplaceProductError("Product price is too large.")
        cleaned["price"] = format(price, "f")

        currency = cleaned.get("currency")
        if (
            not isinstance(currency, str)
            or len(currency) != 3
            or not currency.isascii()
            or not currency.isalpha()
            or currency != currency.upper()
        ):
            raise InvalidMarketplaceProductError(
                "Currency must be a three-letter uppercase code."
            )

        quantity = cleaned.get("available_quantity")
        if type(quantity) is not int or quantity < 0:
            raise InvalidMarketplaceProductError(
                "Available quantity must be a non-negative integer."
            )

        availability = cleaned.get("availability_status")
        if availability not in {
            "in_stock",
            "made_to_order",
            "out_of_stock",
        }:
            raise InvalidMarketplaceProductError(
                "Invalid product availability status."
            )

        if availability == "in_stock" and quantity < 1:
            raise InvalidMarketplaceProductError(
                "In-stock products must have available quantity."
            )
        if availability == "out_of_stock" and quantity != 0:
            raise InvalidMarketplaceProductError(
                "Out-of-stock products must have zero available quantity."
            )

        return cleaned

    @staticmethod
    def _clean_alt_text(alt_text: str | None) -> str | None:
        if alt_text is None:
            return None
        if not isinstance(alt_text, str):
            raise InvalidMarketplaceProductError("Invalid image alt text.")
        value = alt_text.strip()
        if len(value) > 250:
            raise InvalidMarketplaceProductError(
                "Image alt text must not exceed 250 characters."
            )
        return value or None

    def _require_approved_seller(self, user_id: str) -> None:
        application = self.repository.get_seller_application(user_id)
        if not application or application.get("status") != "approved":
            raise MarketplaceProductAccessError(
                "Only approved sellers can manage product listings."
            )

    def list_products(
        self,
        *,
        limit: int = 20,
        offset: int = 0,
        query: str | None = None,
        currency: str | None = None,
        seller_id: str | None = None,
    ) -> list[dict]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise InvalidMarketplaceProductError("Invalid product page size.")
        if type(offset) is not int or not 0 <= offset <= 100000:
            raise InvalidMarketplaceProductError("Invalid product page offset.")

        if query is not None:
            query = query.strip()
            if len(query) > 100:
                raise InvalidMarketplaceProductError(
                    "Product search must not exceed 100 characters."
                )
            query = query or None

        if currency is not None:
            currency = currency.strip().upper()
            if len(currency) != 3 or not currency.isascii() or not currency.isalpha():
                raise InvalidMarketplaceProductError("Invalid currency filter.")

        return self.repository.list_products(
            limit=limit,
            offset=offset,
            query=query,
            currency=currency,
            seller_id=seller_id,
        )

    def get_product(self, *, product_id: str) -> dict:
        product = self.repository.get_product(product_id)
        if product is None:
            raise MarketplaceProductNotFoundError("Product not found.")
        return product

    def list_products_by_ids(self, product_ids: list[str]) -> list[dict]:
        if not isinstance(product_ids, list):
            raise InvalidMarketplaceProductError("Invalid product ID list.")
        if not product_ids:
            return []
        return self.repository.list_products_by_ids(product_ids)

    def list_my_products(
        self,
        *,
        seller_id: str,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict]:
        self._require_approved_seller(seller_id)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise InvalidMarketplaceProductError("Invalid product page size.")
        if type(offset) is not int or not 0 <= offset <= 100000:
            raise InvalidMarketplaceProductError("Invalid product page offset.")
        return self.repository.list_seller_products(
            seller_id=seller_id,
            limit=limit,
            offset=offset,
        )

    def create_product(self, *, seller_id: str, values: dict) -> dict:
        self._require_approved_seller(seller_id)
        cleaned = self._clean_values(values)
        try:
            return self.repository.create_product(
                seller_id=seller_id,
                values=cleaned,
            )
        except MarketplaceProductConflict as exc:
            raise MarketplaceProductConflictError(str(exc)) from exc

    def update_product(
        self,
        *,
        product_id: str,
        seller_id: str,
        values: dict,
    ) -> dict:
        self._require_approved_seller(seller_id)
        if not values:
            raise InvalidMarketplaceProductError(
                "At least one product field must be provided."
            )

        current = self.repository.get_owned_product(
            product_id=product_id,
            seller_id=seller_id,
        )
        if current is None or current.get("status") == "archived":
            raise MarketplaceProductNotFoundError("Product not found.")

        merged = {
            "name": current["name"],
            "description": current.get("description"),
            "price": current["price"],
            "currency": current["currency"],
            "available_quantity": current["available_quantity"],
            "availability_status": current["availability_status"],
        }
        merged.update(values)
        cleaned = self._clean_values(merged)

        try:
            return self.repository.update_product(
                product_id=product_id,
                seller_id=seller_id,
                values=cleaned,
            )
        except MarketplaceProductNotFound as exc:
            raise MarketplaceProductNotFoundError(str(exc)) from exc
        except MarketplaceProductConflict as exc:
            raise MarketplaceProductConflictError(str(exc)) from exc

    def add_product_image(
        self,
        *,
        product_id: str,
        seller_id: str,
        filename: str,
        content: bytes,
        alt_text: str | None = None,
    ) -> dict:
        self._require_approved_seller(seller_id)
        product = self.repository.get_owned_product(
            product_id=product_id,
            seller_id=seller_id,
        )
        if product is None or product.get("status") == "archived":
            raise MarketplaceProductNotFoundError("Product not found.")

        images = self.repository.get_product_images(product_id)
        if len(images) >= self.MAX_IMAGES_PER_PRODUCT:
            raise MarketplaceProductConflictError(
                "A product cannot have more than eight images."
            )

        used_orders = {
            image.get("display_order")
            for image in images
        }
        display_order = next(
            order
            for order in range(self.MAX_IMAGES_PER_PRODUCT)
            if order not in used_orders
        )

        clean_alt_text = self._clean_alt_text(alt_text)
        try:
            normalized, metadata = normalize_product_image(filename, content)
        except ProductImageStorageError as exc:
            raise InvalidMarketplaceProductError(str(exc)) from exc

        image_id = str(uuid4())
        storage_path = f"{product_id}/{image_id}.webp"

        try:
            self.image_storage.save(storage_path, normalized)
        except ProductImageStorageError as exc:
            raise MarketplaceProductStorageUnavailableError(
                "Product-image storage is unavailable."
            ) from exc
        except Exception as exc:
            raise MarketplaceProductStorageUnavailableError(
                "Product-image storage is unavailable."
            ) from exc

        try:
            return self.repository.add_product_image(
                product_id=product_id,
                seller_id=seller_id,
                image={
                    "image_id": image_id,
                    "storage_path": storage_path,
                    "mime_type": metadata["mime_type"],
                    "size_bytes": metadata["size_bytes"],
                    "display_order": display_order,
                    "alt_text": clean_alt_text,
                },
            )
        except Exception as exc:
            # The database may have committed the image even if its response
            # was lost. Verify before compensating by deleting the stored file.
            try:
                registered_image = self.repository.get_product_image(
                    product_id=product_id,
                    image_id=image_id,
                )
            except Exception as verification_exc:
                # Preserve the file when the database outcome is unknown.
                raise MarketplaceProductStorageUnavailableError(
                    "The image registration outcome could not be verified."
                ) from verification_exc

            if registered_image is not None:
                return registered_image

            try:
                self.image_storage.delete(storage_path)
            except Exception as cleanup_exc:
                raise MarketplaceProductStorageUnavailableError(
                    "The image could not be registered or safely cleaned up."
                ) from cleanup_exc

            if isinstance(exc, MarketplaceProductNotFound):
                raise MarketplaceProductNotFoundError(str(exc)) from exc
            if isinstance(exc, MarketplaceProductConflict):
                raise MarketplaceProductConflictError(str(exc)) from exc
            raise

    def delete_product_image(
        self,
        *,
        product_id: str,
        seller_id: str,
        image_id: str,
    ) -> None:
        self._require_approved_seller(seller_id)
        image = self.repository.get_product_image(
            product_id=product_id,
            image_id=image_id,
        )
        if image is None:
            raise MarketplaceProductNotFoundError("Product image not found.")

        try:
            self.repository.delete_product_image(
                product_id=product_id,
                seller_id=seller_id,
                image_id=image_id,
            )
        except MarketplaceProductNotFound as exc:
            raise MarketplaceProductNotFoundError(str(exc)) from exc
        except MarketplaceProductConflict as exc:
            raise MarketplaceProductConflictError(str(exc)) from exc

        try:
            self.image_storage.delete(image["storage_path"])
        except Exception as exc:
            raise MarketplaceProductStorageUnavailableError(
                "The image record was removed, but private storage cleanup failed."
            ) from exc

    def publish_product(
        self,
        *,
        product_id: str,
        seller_id: str,
    ) -> dict:
        self._require_approved_seller(seller_id)
        product = self.repository.get_owned_product(
            product_id=product_id,
            seller_id=seller_id,
        )
        if product is None or product.get("status") == "archived":
            raise MarketplaceProductNotFoundError("Product not found.")
        if not self.repository.get_product_images(product_id):
            raise MarketplaceProductConflictError(
                "Add at least one product image before publishing."
            )
        try:
            return self.repository.set_product_status(
                product_id=product_id,
                seller_id=seller_id,
                status="active",
            )
        except MarketplaceProductNotFound as exc:
            raise MarketplaceProductNotFoundError(str(exc)) from exc
        except MarketplaceProductConflict as exc:
            raise MarketplaceProductConflictError(str(exc)) from exc

    def archive_product(
        self,
        *,
        product_id: str,
        seller_id: str,
    ) -> dict:
        self._require_approved_seller(seller_id)
        product = self.repository.get_owned_product(
            product_id=product_id,
            seller_id=seller_id,
        )
        if product is None or product.get("status") == "archived":
            raise MarketplaceProductNotFoundError("Product not found.")
        try:
            return self.repository.set_product_status(
                product_id=product_id,
                seller_id=seller_id,
                status="archived",
            )
        except MarketplaceProductNotFound as exc:
            raise MarketplaceProductNotFoundError(str(exc)) from exc
        except MarketplaceProductConflict as exc:
            raise MarketplaceProductConflictError(str(exc)) from exc

    def get_product_image_for_viewer(
        self,
        *,
        product_id: str,
        image_id: str,
        viewer_id: str,
    ) -> dict:
        # Public access is limited to active products. Owners may also
        # retrieve images belonging to their own drafts or archived products.
        product = self.repository.get_product(product_id)
        if product is None:
            product = self.repository.get_owned_product(
                product_id=product_id,
                seller_id=viewer_id,
            )
        if product is None:
            raise MarketplaceProductNotFoundError("Product not found.")

        image = self.repository.get_product_image(
            product_id=product_id,
            image_id=image_id,
        )
        if image is None:
            raise MarketplaceProductNotFoundError("Product image not found.")
        return image

    def read_product_image(
        self,
        *,
        storage_path: str,
    ) -> bytes:
        try:
            return self.image_storage.read(storage_path)
        except ProductImageStorageError as exc:
            raise MarketplaceProductStorageUnavailableError(
                "Product-image storage is unavailable."
            ) from exc
        except Exception as exc:
            raise MarketplaceProductStorageUnavailableError(
                "Product-image storage is unavailable."
            ) from exc
