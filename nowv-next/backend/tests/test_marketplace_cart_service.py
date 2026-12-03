import pytest

from app.repositories.supabase_marketplace_cart import (
    MarketplaceCartProductNotFound,
    MarketplaceCartProductUnavailable,
    MarketplaceCartQuantityExceeded,
    MarketplaceCartNegotiatedTermsConflict,
)
from app.services.marketplace_cart import (
    InvalidMarketplaceCartError,
    MarketplaceCartProductNotFoundError,
    MarketplaceCartProductUnavailableError,
    MarketplaceCartQuantityExceededError,
    MarketplaceCartNegotiatedTermsConflictError,
    MarketplaceCartService,
)


BUYER = "NOWV-BUYER-CART"
PRODUCT_A = "11111111-1111-4111-8111-111111111111"
PRODUCT_B = "22222222-2222-4222-8222-222222222222"


def product(product_id, *, availability="in_stock", quantity=8):
    return {
        "product_id": product_id,
        "seller_id": "NOWV-SELLER001",
        "name": "Cart test product",
        "price": "20.00",
        "currency": "CNY",
        "available_quantity": quantity,
        "availability_status": availability,
        "status": "active",
        "images": [],
        "seller": None,
    }


class FakeCartRepository:
    def __init__(self):
        self.cart = None
        self.set_calls = []
        self.line_set_calls = []
        self.remove_calls = []
        self.clear_calls = []
        self.error = None

    def set_item_quantity(self, *, buyer_id, product_id, quantity):
        if self.error:
            raise self.error
        self.set_calls.append((buyer_id, product_id, quantity))
        if self.cart is None:
            self.cart = {
                "cart_id": "33333333-3333-4333-8333-333333333333",
                "buyer_id": buyer_id,
                "status": "active",
                "created_at": "2026-12-02T00:00:00+00:00",
                "updated_at": "2026-12-02T00:00:00+00:00",
                "items": [],
            }
        found = next(
            (row for row in self.cart["items"]
             if row["product_id"] == product_id),
            None,
        )
        if found:
            found["quantity"] = quantity
        else:
            self.cart["items"].append({
                "cart_item_id": "44444444-4444-4444-8444-444444444444",
                "cart_id": self.cart["cart_id"],
                "product_id": product_id,
                "quantity": quantity,
                "pricing_mode": "listed",
                "created_at": "2026-12-02T00:00:00+00:00",
                "updated_at": "2026-12-02T00:00:00+00:00",
            })

    def set_line_quantity(self, *, buyer_id, cart_item_id, quantity):
        if self.error:
            raise self.error
        self.line_set_calls.append((buyer_id, cart_item_id, quantity))
        if self.cart is None or self.cart["buyer_id"] != buyer_id:
            raise MarketplaceCartProductNotFound("Cart line not found.")
        found = next(
            (
                row for row in self.cart["items"]
                if row["cart_item_id"] == cart_item_id
            ),
            None,
        )
        if found is None:
            raise MarketplaceCartProductNotFound("Cart line not found.")
        if found["pricing_mode"] != "listed":
            raise MarketplaceCartNegotiatedTermsConflict(
                "Accepted negotiated cart terms cannot be changed."
            )
        found["quantity"] = quantity

    def get_active_cart(self, *, buyer_id):
        if self.cart is None or self.cart["buyer_id"] != buyer_id:
            return None
        return {
            **self.cart,
            "items": [dict(item) for item in self.cart["items"]],
        }

    def remove_item(self, *, buyer_id, cart_item_id):
        self.remove_calls.append((buyer_id, cart_item_id))
        if self.cart and self.cart["buyer_id"] == buyer_id:
            self.cart["items"] = [
                item for item in self.cart["items"]
                if item["cart_item_id"] != cart_item_id
            ]

    def clear_cart(self, *, buyer_id):
        self.clear_calls.append(buyer_id)
        if self.cart and self.cart["buyer_id"] == buyer_id:
            self.cart["items"] = []


class FakeProducts:
    def __init__(self):
        self.products = {
            PRODUCT_A: product(PRODUCT_A),
            PRODUCT_B: product(PRODUCT_B, availability="made_to_order", quantity=0),
        }
        self.lookup_calls = []

    def list_products_by_ids(self, product_ids):
        self.lookup_calls.append(list(product_ids))
        return [
            self.products[product_id]
            for product_id in product_ids
            if product_id in self.products
        ]


@pytest.fixture
def setup_service():
    repository = FakeCartRepository()
    products = FakeProducts()
    service = MarketplaceCartService(repository, products)
    return repository, products, service


def test_set_item_quantity_creates_cart_and_uses_absolute_quantity(setup_service):
    repository, _, service = setup_service

    first = service.set_item_quantity(
        buyer_id=BUYER, product_id=PRODUCT_A, quantity=3
    )
    second = service.set_item_quantity(
        buyer_id=BUYER, product_id=PRODUCT_A, quantity=5
    )

    assert repository.set_calls == [
        (BUYER, PRODUCT_A, 3),
        (BUYER, PRODUCT_A, 5),
    ]
    assert len(second["items"]) == 1
    assert second["items"][0]["quantity"] == 5
    assert second["items"][0]["pricing_mode"] == "listed"
    assert first["items"][0]["quantity"] == 3


def test_set_line_quantity_updates_only_the_exact_listed_line(setup_service):
    repository, _, service = setup_service
    service.set_item_quantity(
        buyer_id=BUYER, product_id=PRODUCT_A, quantity=3
    )
    repository.cart["items"].append({
        "cart_item_id": "55555555-5555-4555-8555-555555555555",
        "cart_id": repository.cart["cart_id"],
        "product_id": PRODUCT_A,
        "quantity": 7,
        "pricing_mode": "negotiated",
        "marketplace_offer_id": "66666666-6666-4666-8666-666666666666",
        "created_at": "2026-12-02T00:00:00+00:00",
        "updated_at": "2026-12-02T00:00:00+00:00",
    })

    cart = service.set_line_quantity(
        buyer_id=BUYER,
        cart_item_id="44444444-4444-4444-8444-444444444444",
        quantity=5,
    )

    assert repository.line_set_calls == [(
        BUYER,
        "44444444-4444-4444-8444-444444444444",
        5,
    )]
    assert [
        (item["pricing_mode"], item["quantity"])
        for item in cart["items"]
    ] == [("listed", 5), ("negotiated", 7)]


def test_set_line_quantity_rejects_invalid_cart_item_uuid(setup_service):
    _, _, service = setup_service
    with pytest.raises(InvalidMarketplaceCartError):
        service.set_line_quantity(
            buyer_id=BUYER, cart_item_id="not-a-uuid", quantity=2
        )


@pytest.mark.parametrize(
    ("repository_error", "service_error"),
    [
        (MarketplaceCartProductNotFound(), MarketplaceCartProductNotFoundError),
        (MarketplaceCartProductUnavailable(), MarketplaceCartProductUnavailableError),
        (MarketplaceCartQuantityExceeded(), MarketplaceCartQuantityExceededError),
        (
            MarketplaceCartNegotiatedTermsConflict(),
            MarketplaceCartNegotiatedTermsConflictError,
        ),
    ],
)
def test_set_line_quantity_maps_repository_errors(
    setup_service, repository_error, service_error
):
    repository, _, service = setup_service
    repository.error = repository_error

    with pytest.raises(service_error):
        service.set_line_quantity(
            buyer_id=BUYER,
            cart_item_id="44444444-4444-4444-8444-444444444444",
            quantity=2,
        )


def test_get_cart_enriches_products_and_flags_reduced_stock(setup_service):
    repository, products, service = setup_service
    service.set_item_quantity(buyer_id=BUYER, product_id=PRODUCT_A, quantity=5)
    products.products[PRODUCT_A]["available_quantity"] = 2

    cart = service.get_cart(buyer_id=BUYER)

    assert cart["items"][0]["availability_issue"] == "quantity_exceeds_available"
    assert cart["items"][0]["product"]["name"] == "Cart test product"


def test_made_to_order_can_be_added_without_stock_count(setup_service):
    _, _, service = setup_service

    cart = service.set_item_quantity(
        buyer_id=BUYER, product_id=PRODUCT_B, quantity=20
    )

    assert cart["items"][0]["availability_issue"] is None


def test_missing_product_is_flagged_when_cart_is_retrieved(setup_service):
    repository, products, service = setup_service
    service.set_item_quantity(buyer_id=BUYER, product_id=PRODUCT_A, quantity=1)
    del products.products[PRODUCT_A]

    cart = service.get_cart(buyer_id=BUYER)

    assert cart["items"][0]["product"] is None
    assert cart["items"][0]["availability_issue"] == "product_unavailable"


@pytest.mark.parametrize("quantity", [0, -1, 10001, True, 1.5, "2"])
def test_invalid_quantities_are_rejected(setup_service, quantity):
    _, _, service = setup_service

    with pytest.raises(InvalidMarketplaceCartError):
        service.set_item_quantity(
            buyer_id=BUYER, product_id=PRODUCT_A, quantity=quantity
        )


def test_invalid_product_uuid_is_rejected(setup_service):
    _, _, service = setup_service

    with pytest.raises(InvalidMarketplaceCartError):
        service.set_item_quantity(
            buyer_id=BUYER, product_id="not-a-uuid", quantity=1
        )


@pytest.mark.parametrize(
    ("repository_error", "service_error"),
    [
        (MarketplaceCartProductNotFound(), MarketplaceCartProductNotFoundError),
        (MarketplaceCartProductUnavailable(), MarketplaceCartProductUnavailableError),
        (MarketplaceCartQuantityExceeded(), MarketplaceCartQuantityExceededError),
    ],
)
def test_database_stock_errors_are_mapped(setup_service, repository_error, service_error):
    repository, _, service = setup_service
    repository.error = repository_error

    with pytest.raises(service_error):
        service.set_item_quantity(
            buyer_id=BUYER, product_id=PRODUCT_A, quantity=1
        )


def test_remove_and_clear_are_buyer_scoped_and_remove_one_cart_line(setup_service):
    repository, _, service = setup_service
    service.set_item_quantity(buyer_id=BUYER, product_id=PRODUCT_A, quantity=1)

    # A second accepted deal for the same product is a separate cart line.
    repository.cart["items"].append({
        "cart_item_id": "55555555-5555-4555-8555-555555555555",
        "cart_id": repository.cart["cart_id"],
        "product_id": PRODUCT_A,
        "quantity": 2,
        "pricing_mode": "negotiated",
        "marketplace_offer_id": "66666666-6666-4666-8666-666666666666",
        "created_at": "2026-12-02T00:00:00+00:00",
        "updated_at": "2026-12-02T00:00:00+00:00",
    })

    after_remove = service.remove_item(
        buyer_id=BUYER,
        cart_item_id="44444444-4444-4444-8444-444444444444",
    )
    assert repository.remove_calls == [
        (BUYER, "44444444-4444-4444-8444-444444444444")
    ]
    assert len(after_remove["items"]) == 1
    assert after_remove["items"][0]["cart_item_id"] == (
        "55555555-5555-4555-8555-555555555555"
    )

    after_clear = service.clear_cart(buyer_id=BUYER)
    assert repository.clear_calls == [BUYER]
    assert after_clear["items"] == []


def test_empty_cart_returns_none(setup_service):
    _, _, service = setup_service
    assert service.get_cart(buyer_id=BUYER) is None
