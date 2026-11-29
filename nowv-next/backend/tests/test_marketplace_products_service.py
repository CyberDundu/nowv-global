from decimal import Decimal
from io import BytesIO

import pytest
from PIL import Image

from app.repositories.supabase_marketplace_products import (
    MarketplaceProductConflict,
    MarketplaceProductNotFound,
)
from app.services.marketplace_products import (
    InvalidMarketplaceProductError,
    MarketplaceProductAccessError,
    MarketplaceProductConflictError,
    MarketplaceProductNotFoundError,
    MarketplaceProductService,
    MarketplaceProductStorageUnavailableError,
)
from app.services.product_image_storage import ProductImageStorageError


SELLER = "NOWV-SELLER001"
PRODUCT_ID = "11111111-1111-4111-8111-111111111111"
IMAGE_ID = "22222222-2222-4222-8222-222222222222"


def valid_values():
    return {
        "name": "  Industrial Pump  ",
        "description": "  Heavy-duty pump  ",
        "price": Decimal("125.500000"),
        "currency": "USD",
        "available_quantity": 12,
        "availability_status": "in_stock",
    }


def image_bytes():
    output = BytesIO()
    Image.new("RGB", (20, 20), "blue").save(output, format="JPEG")
    return output.getvalue()


class FakeProductRepository:
    def __init__(self):
        self.application = {"status": "approved"}
        self.product = {
            "product_id": PRODUCT_ID,
            "seller_id": SELLER,
            **valid_values(),
            "status": "draft",
        }
        self.images = []
        self.created = []
        self.updated = []
        self.status_changes = []
        self.deleted_images = []
        self.add_error = None
        self.delete_error = None

    def get_seller_application(self, user_id):
        return self.application

    def get_product(self, product_id):
        if self.product["status"] != "active":
            return None
        return self.product

    def list_products(self, **kwargs):
        self.list_args = kwargs
        return []

    def list_seller_products(self, **kwargs):
        return []

    def create_product(self, *, seller_id, values):
        result = {**values, "seller_id": seller_id, "status": "draft"}
        self.created.append(result)
        return result

    def update_product(self, *, product_id, seller_id, values):
        self.updated.append(values)
        self.product.update(values)
        return self.product

    def set_product_status(self, *, product_id, seller_id, status):
        self.status_changes.append(status)
        self.product["status"] = status
        return self.product

    def get_product_images(self, product_id):
        return list(self.images)

    def add_product_image(self, *, product_id, seller_id, image):
        if self.add_error:
            raise self.add_error
        result = {**image, "product_id": product_id}
        self.images.append(result)
        return result

    def get_owned_product(self, *, product_id, seller_id):
        if seller_id != self.product["seller_id"]:
            return None
        return self.product

    def get_product_image(self, *, product_id, image_id):
        return next(
            (image for image in self.images if image["image_id"] == image_id),
            None,
        )

    def delete_product_image(self, *, product_id, seller_id, image_id):
        if self.delete_error:
            raise self.delete_error
        image = self.get_product_image(
            product_id=product_id,
            image_id=image_id,
        )
        if image is None or seller_id != self.product["seller_id"]:
            raise MarketplaceProductNotFound("Not found.")
        self.images.remove(image)
        self.deleted_images.append(image)
        return image


class FakeImageStorage:
    def __init__(self):
        self.files = {}
        self.deleted = []
        self.save_error = None
        self.delete_error = None
        self.read_error = None

    def save(self, storage_path, content):
        if self.save_error:
            raise self.save_error
        self.files[storage_path] = content

    def read(self, storage_path):
        if self.read_error:
            raise self.read_error
        return self.files[storage_path]

    def delete(self, storage_path):
        if self.delete_error:
            raise self.delete_error
        self.deleted.append(storage_path)
        self.files.pop(storage_path, None)


@pytest.fixture
def setup_service():
    repository = FakeProductRepository()
    storage = FakeImageStorage()
    service = MarketplaceProductService(repository, storage)
    return repository, storage, service


def test_create_product_requires_approved_seller(setup_service):
    repository, _, service = setup_service
    repository.application = {"status": "pending"}

    with pytest.raises(MarketplaceProductAccessError):
        service.create_product(seller_id=SELLER, values=valid_values())

    assert repository.created == []


def test_create_product_cleans_values_and_starts_as_draft(setup_service):
    repository, _, service = setup_service

    result = service.create_product(seller_id=SELLER, values=valid_values())

    assert result["name"] == "Industrial Pump"
    assert result["description"] == "Heavy-duty pump"
    assert result["price"] == "125.500000"
    assert result["status"] == "draft"


@pytest.mark.parametrize(
    "changes",
    [
        {"name": "   "},
        {"name": "x" * 161},
        {"currency": "us"},
        {"currency": "US1"},
        {"price": 0},
        {"price": -1},
        {"price": "NaN"},
        {"price": "Infinity"},
        {"price": "1.1234567"},
        {"available_quantity": -1},
        {"available_quantity": True},
        {"availability_status": "unknown"},
        {"available_quantity": 0, "availability_status": "in_stock"},
        {"available_quantity": 2, "availability_status": "out_of_stock"},
    ],
)
def test_create_product_rejects_invalid_values(setup_service, changes):
    _, _, service = setup_service
    values = valid_values()
    values.update(changes)

    with pytest.raises(InvalidMarketplaceProductError):
        service.create_product(seller_id=SELLER, values=values)


def test_list_products_normalizes_filters(setup_service):
    repository, _, service = setup_service

    service.list_products(query="  pump  ", currency="usd", limit=10)

    assert repository.list_args["query"] == "pump"
    assert repository.list_args["currency"] == "USD"
    assert repository.list_args["limit"] == 10


def test_update_product_merges_existing_values(setup_service):
    repository, _, service = setup_service

    result = service.update_product(
        product_id=PRODUCT_ID,
        seller_id=SELLER,
        values={"name": "Updated pump"},
    )

    assert result["name"] == "Updated pump"
    assert repository.updated[0]["price"] == "125.500000"
    assert repository.updated[0]["currency"] == "USD"


def test_update_product_rejects_empty_update(setup_service):
    _, _, service = setup_service

    with pytest.raises(InvalidMarketplaceProductError):
        service.update_product(
            product_id=PRODUCT_ID,
            seller_id=SELLER,
            values={},
        )


def test_update_product_rejects_another_sellers_listing(setup_service):
    _, _, service = setup_service

    with pytest.raises(MarketplaceProductNotFoundError):
        service.update_product(
            product_id=PRODUCT_ID,
            seller_id="NOWV-OTHER001",
            values={"name": "Not yours"},
        )


def test_add_image_saves_normalized_webp_and_metadata(setup_service):
    repository, storage, service = setup_service

    result = service.add_product_image(
        product_id=PRODUCT_ID,
        seller_id=SELLER,
        filename="pump.jpg",
        content=image_bytes(),
        alt_text="  Industrial pump  ",
    )

    assert result["mime_type"] == "image/webp"
    assert result["display_order"] == 0
    assert result["alt_text"] == "Industrial pump"
    assert result["storage_path"].endswith(".webp")
    assert result["storage_path"] in storage.files
    assert len(storage.files[result["storage_path"]]) > 0


def test_add_image_assigns_first_free_display_order(setup_service):
    repository, _, service = setup_service
    repository.images = [
        {"image_id": f"old-{index}", "display_order": index}
        for index in (0, 2)
    ]

    result = service.add_product_image(
        product_id=PRODUCT_ID,
        seller_id=SELLER,
        filename="pump.jpg",
        content=image_bytes(),
    )

    assert result["display_order"] == 1


def test_add_image_enforces_eight_image_limit(setup_service):
    repository, storage, service = setup_service
    repository.images = [
        {"image_id": str(index), "display_order": index}
        for index in range(8)
    ]

    with pytest.raises(MarketplaceProductConflictError):
        service.add_product_image(
            product_id=PRODUCT_ID,
            seller_id=SELLER,
            filename="pump.jpg",
            content=image_bytes(),
        )

    assert storage.files == {}


def test_add_image_rejects_unapproved_seller(setup_service):
    repository, storage, service = setup_service
    repository.application = {"status": "rejected"}

    with pytest.raises(MarketplaceProductAccessError):
        service.add_product_image(
            product_id=PRODUCT_ID,
            seller_id=SELLER,
            filename="pump.jpg",
            content=image_bytes(),
        )

    assert storage.files == {}


def test_add_image_cleans_storage_when_database_insert_fails(setup_service):
    repository, storage, service = setup_service
    repository.add_error = MarketplaceProductConflict("Conflict.")

    with pytest.raises(MarketplaceProductConflictError):
        service.add_product_image(
            product_id=PRODUCT_ID,
            seller_id=SELLER,
            filename="pump.jpg",
            content=image_bytes(),
        )

    assert len(storage.deleted) == 1
    assert storage.files == {}


def test_add_image_preserves_file_when_database_commit_succeeded(
    setup_service,
):
    repository, storage, service = setup_service
    original_add = repository.add_product_image

    def commit_then_raise(**kwargs):
        original_add(**kwargs)
        raise RuntimeError("Response lost after database commit.")

    repository.add_product_image = commit_then_raise

    result = service.add_product_image(
        product_id=PRODUCT_ID,
        seller_id=SELLER,
        filename="pump.jpg",
        content=image_bytes(),
    )

    assert result["product_id"] == PRODUCT_ID
    assert result["storage_path"] in storage.files
    assert storage.deleted == []
    assert len(repository.images) == 1


def test_add_image_preserves_file_when_commit_outcome_cannot_be_verified(
    setup_service,
):
    repository, storage, service = setup_service
    repository.add_error = MarketplaceProductConflict("Conflict.")

    def fail_verification(**kwargs):
        raise RuntimeError("Database unavailable.")

    repository.get_product_image = fail_verification

    with pytest.raises(MarketplaceProductStorageUnavailableError):
        service.add_product_image(
            product_id=PRODUCT_ID,
            seller_id=SELLER,
            filename="pump.jpg",
            content=image_bytes(),
        )

    assert len(storage.files) == 1
    assert storage.deleted == []


def test_add_image_reports_failed_storage_cleanup(setup_service):
    repository, storage, service = setup_service
    repository.add_error = MarketplaceProductConflict("Conflict.")
    storage.delete_error = ProductImageStorageError("Storage failure.")

    with pytest.raises(MarketplaceProductStorageUnavailableError):
        service.add_product_image(
            product_id=PRODUCT_ID,
            seller_id=SELLER,
            filename="pump.jpg",
            content=image_bytes(),
        )

    assert len(storage.files) == 1


def test_add_image_maps_invalid_image_to_validation_error(setup_service):
    _, _, service = setup_service

    with pytest.raises(InvalidMarketplaceProductError):
        service.add_product_image(
            product_id=PRODUCT_ID,
            seller_id=SELLER,
            filename="pump.jpg",
            content=b"not an image",
        )


def test_publish_requires_at_least_one_image(setup_service):
    repository, _, service = setup_service

    with pytest.raises(MarketplaceProductConflictError):
        service.publish_product(
            product_id=PRODUCT_ID,
            seller_id=SELLER,
        )

    assert repository.status_changes == []


def test_publish_activates_product_with_image(setup_service):
    repository, _, service = setup_service
    repository.images.append({"image_id": IMAGE_ID, "display_order": 0})

    result = service.publish_product(
        product_id=PRODUCT_ID,
        seller_id=SELLER,
    )

    assert result["status"] == "active"
    assert repository.status_changes == ["active"]


def test_archive_product_changes_status(setup_service):
    repository, _, service = setup_service

    result = service.archive_product(
        product_id=PRODUCT_ID,
        seller_id=SELLER,
    )

    assert result["status"] == "archived"


def test_delete_image_removes_database_record_then_storage(setup_service):
    repository, storage, service = setup_service
    path = f"{PRODUCT_ID}/{IMAGE_ID}.webp"
    repository.images = [{
        "image_id": IMAGE_ID,
        "storage_path": path,
        "display_order": 0,
    }]
    storage.files[path] = b"webp"

    service.delete_product_image(
        product_id=PRODUCT_ID,
        seller_id=SELLER,
        image_id=IMAGE_ID,
    )

    assert repository.images == []
    assert storage.deleted == [path]


def test_delete_image_does_not_remove_storage_if_database_rejects(setup_service):
    repository, storage, service = setup_service
    path = f"{PRODUCT_ID}/{IMAGE_ID}.webp"
    repository.images = [{
        "image_id": IMAGE_ID,
        "storage_path": path,
        "display_order": 0,
    }]
    storage.files[path] = b"webp"
    repository.delete_error = MarketplaceProductConflict("Cannot remove last image.")

    with pytest.raises(MarketplaceProductConflictError):
        service.delete_product_image(
            product_id=PRODUCT_ID,
            seller_id=SELLER,
            image_id=IMAGE_ID,
        )

    assert path in storage.files
    assert storage.deleted == []


def test_read_image_maps_storage_failure(setup_service):
    _, storage, service = setup_service
    storage.read_error = ProductImageStorageError("Unavailable.")

    with pytest.raises(MarketplaceProductStorageUnavailableError):
        service.read_product_image(storage_path="invalid")
