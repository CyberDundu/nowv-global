import pytest

from app.services.marketplace_favorites import (
    InvalidMarketplaceFavoriteError,
    MarketplaceFavoriteProductNotFoundError,
    MarketplaceFavoritesService,
)
from app.services.marketplace_products import MarketplaceProductNotFoundError


BUYER = "NOWV-BUYER001"
PRODUCT_A = "11111111-1111-4111-8111-111111111111"
PRODUCT_B = "22222222-2222-4222-8222-222222222222"


def product(product_id):
    return {
        "product_id": product_id,
        "seller_id": "NOWV-SELLER001",
        "name": "Test product",
        "price": "10.00",
        "currency": "CNY",
        "available_quantity": 5,
        "availability_status": "in_stock",
        "status": "active",
        "images": [],
        "seller": None,
    }


class FakeFavoritesRepository:
    def __init__(self):
        self.ids = []
        self.added = []
        self.removed = []
        self.page = []

    def add_favorite(self, *, user_id, product_id):
        self.added.append((user_id, product_id))
        if product_id not in self.ids:
            self.ids.insert(0, product_id)
        return True

    def remove_favorite(self, *, user_id, product_id):
        self.removed.append((user_id, product_id))
        self.ids = [value for value in self.ids if value != product_id]

    def list_favorite_product_ids(self, *, user_id, limit, offset):
        self.page.append((user_id, limit, offset))
        return self.ids[offset:offset + limit]


class FakeProducts:
    def __init__(self):
        self.products = {
            PRODUCT_A: product(PRODUCT_A),
            PRODUCT_B: product(PRODUCT_B),
        }
        self.lookup_calls = []

    def get_product(self, *, product_id):
        result = self.products.get(product_id)
        if result is None:
            raise MarketplaceProductNotFoundError("Product not found.")
        return result

    def list_products_by_ids(self, product_ids):
        self.lookup_calls.append(list(product_ids))
        return [
            self.products[value]
            for value in product_ids
            if value in self.products
        ]


@pytest.fixture
def setup_service():
    repository = FakeFavoritesRepository()
    products = FakeProducts()
    service = MarketplaceFavoritesService(repository, products)
    return repository, products, service


def test_add_favorite_uses_user_and_product(setup_service):
    repository, _, service = setup_service
    service.add_favorite(user_id=BUYER, product_id=PRODUCT_A)
    assert repository.added == [(BUYER, PRODUCT_A)]
    assert repository.ids == [PRODUCT_A]


def test_duplicate_add_does_not_duplicate_saved_product(setup_service):
    repository, _, service = setup_service
    service.add_favorite(user_id=BUYER, product_id=PRODUCT_A)
    service.add_favorite(user_id=BUYER, product_id=PRODUCT_A)
    assert repository.ids == [PRODUCT_A]


def test_add_favorite_rejects_missing_product(setup_service):
    repository, _, service = setup_service
    with pytest.raises(MarketplaceFavoriteProductNotFoundError):
        service.add_favorite(
            user_id=BUYER,
            product_id="33333333-3333-4333-8333-333333333333",
        )
    assert repository.added == []


def test_remove_favorite_is_user_scoped(setup_service):
    repository, _, service = setup_service
    service.remove_favorite(user_id=BUYER, product_id=PRODUCT_A)
    assert repository.removed == [(BUYER, PRODUCT_A)]


def test_list_favorites_preserves_save_order(setup_service):
    repository, products, service = setup_service
    repository.ids = [PRODUCT_B, PRODUCT_A]
    result = service.list_favorites(user_id=BUYER, limit=20, offset=0)
    assert [item["product_id"] for item in result] == [PRODUCT_B, PRODUCT_A]
    assert products.lookup_calls == [[PRODUCT_B, PRODUCT_A]]
    assert repository.page == [(BUYER, 20, 0)]


def test_list_favorites_omits_products_no_longer_active(setup_service):
    repository, products, service = setup_service
    repository.ids = [PRODUCT_B, PRODUCT_A]
    del products.products[PRODUCT_B]
    result = service.list_favorites(user_id=BUYER)
    assert [item["product_id"] for item in result] == [PRODUCT_A]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"limit": 0, "offset": 0},
        {"limit": 101, "offset": 0},
        {"limit": 10, "offset": -1},
        {"limit": 10, "offset": 100001},
        {"limit": True, "offset": 0},
    ],
)
def test_list_favorites_rejects_invalid_pagination(setup_service, kwargs):
    _, _, service = setup_service
    with pytest.raises(InvalidMarketplaceFavoriteError):
        service.list_favorites(user_id=BUYER, **kwargs)


def test_add_favorite_rejects_invalid_uuid(setup_service):
    _, _, service = setup_service
    with pytest.raises(InvalidMarketplaceFavoriteError):
        service.add_favorite(user_id=BUYER, product_id="not-a-uuid")
