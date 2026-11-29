from uuid import UUID

from fastapi import (
    APIRouter, Depends, File, Form, HTTPException, Query, UploadFile,
)
from fastapi.responses import Response

from app.api.dependencies import (
    get_current_session,
    get_marketplace_service,
    get_marketplace_product_service,
    require_marketplace_reviewer,
    require_trusted_origin,
)
from app.api.schemas import (
    ApproveSellerApplicationRequest,
    RejectSellerApplicationRequest,
    SellerApplicationRequest,
    ProductCreateRequest,
    ProductUpdateRequest,
)
from app.services.marketplace_products import (
    InvalidMarketplaceProductError,
    MarketplaceProductAccessError,
    MarketplaceProductConflictError,
    MarketplaceProductNotFoundError,
    MarketplaceProductStorageUnavailableError,
)
from app.services.product_image_storage import MAX_PRODUCT_IMAGE_BYTES

from app.services.marketplace import (
    InvalidMarketplaceInputError,
    MarketplaceService,
    SellerApplicationConflictError,
    SellerApplicationNotFoundError,
)


router = APIRouter(prefix="/marketplace", tags=["Marketplace"])


APPLICANT_FIELDS = {
    "user_id",
    "seller_type",
    "shop_name",
    "shop_description",
    "legal_name",
    "company_registration_number",
    "country",
    "city",
    "business_address",
    "contact_email",
    "contact_phone",
    "website_url",
    "status",
    "rejection_reason",
    "created_at",
    "updated_at",
}

REVIEWER_FIELDS = APPLICANT_FIELDS | {
    "reviewer_notes",
    "reviewed_by",
    "reviewed_at",
}


def _applicant_view(application):
    if application is None:
        return None
    return {
        key: value
        for key, value in application.items()
        if key in APPLICANT_FIELDS
    }


def _reviewer_view(application):
    return {
        key: value
        for key, value in application.items()
        if key in REVIEWER_FIELDS
    }


@router.get("/seller-application")
def get_my_seller_application(
    session=Depends(get_current_session),
    marketplace: MarketplaceService = Depends(get_marketplace_service),
):
    application = marketplace.get_my_application(user_id=session.user_id)
    return {"application": _applicant_view(application)}


@router.post("/seller-application", status_code=201)
def submit_seller_application(
    payload: SellerApplicationRequest,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    marketplace: MarketplaceService = Depends(get_marketplace_service),
):
    try:
        application = marketplace.submit_application(
            user_id=session.user_id,
            values=payload.model_dump(),
        )
    except InvalidMarketplaceInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SellerApplicationConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    return {"application": _applicant_view(application)}


@router.get("/review/applications")
def list_pending_seller_applications(
    limit: int = Query(default=50, ge=1, le=100),
    _: None = Depends(require_marketplace_reviewer),
    marketplace: MarketplaceService = Depends(get_marketplace_service),
):
    applications = marketplace.list_pending(limit=limit)
    return {
        "applications": [
            _reviewer_view(application)
            for application in applications
        ]
    }


@router.post("/review/applications/{user_id}/approve")
def approve_seller_application(
    user_id: str,
    payload: ApproveSellerApplicationRequest,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    __: None = Depends(require_marketplace_reviewer),
    marketplace: MarketplaceService = Depends(get_marketplace_service),
):
    try:
        application = marketplace.approve(
            user_id=user_id,
            reviewer_id=session.user_id,
            reviewer_notes=payload.reviewer_notes,
        )
    except SellerApplicationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    return {"application": _reviewer_view(application)}


@router.post("/review/applications/{user_id}/reject")
def reject_seller_application(
    user_id: str,
    payload: RejectSellerApplicationRequest,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    __: None = Depends(require_marketplace_reviewer),
    marketplace: MarketplaceService = Depends(get_marketplace_service),
):
    try:
        application = marketplace.reject(
            user_id=user_id,
            reviewer_id=session.user_id,
            rejection_reason=payload.rejection_reason,
            reviewer_notes=payload.reviewer_notes,
        )
    except InvalidMarketplaceInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SellerApplicationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    return {"application": _reviewer_view(application)}


# Marketplace product catalog


def _product_action(operation):
    try:
        return operation()
    except InvalidMarketplaceProductError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except MarketplaceProductAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except MarketplaceProductConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except MarketplaceProductNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except MarketplaceProductStorageUnavailableError as exc:
        raise HTTPException(
            status_code=503,
            detail="Product-image storage is temporarily unavailable.",
        ) from exc


def _product_view(product):
    product_id = str(product["product_id"])

    images = [
        {
            "image_id": str(image["image_id"]),
            "url": (
                f"/api/v1/marketplace/products/{product_id}"
                f"/images/{image['image_id']}"
            ),
            "alt_text": image.get("alt_text"),
            "display_order": image["display_order"],
        }
        for image in product.get("images", [])
    ]

    seller = product.get("seller")
    if seller:
        seller = {
            key: seller.get(key)
            for key in (
                "user_id",
                "username",
                "display_name",
                "shop_name",
                "shop_description",
                "country",
                "city",
            )
        }

    result = {
        key: product.get(key)
        for key in (
            "product_id",
            "seller_id",
            "name",
            "description",
            "price",
            "currency",
            "available_quantity",
            "availability_status",
            "created_at",
            "updated_at",
        )
    }
    result["images"] = images

    if "status" in product:
        result["status"] = product["status"]
    if seller is not None:
        result["seller"] = seller

    return result


@router.get("/products")
def list_marketplace_products(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=100000),
    q: str | None = Query(default=None, max_length=100),
    currency: str | None = Query(default=None, min_length=3, max_length=3),
    seller_id: str | None = Query(default=None, max_length=36),
    session=Depends(get_current_session),
    marketplace=Depends(get_marketplace_product_service),
):
    products = _product_action(
        lambda: marketplace.list_products(
            limit=limit,
            offset=offset,
            query=q,
            currency=currency,
            seller_id=seller_id,
        )
    )
    return {"products": [_product_view(product) for product in products]}


@router.get("/my-products")
def list_my_marketplace_products(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=100000),
    session=Depends(get_current_session),
    marketplace=Depends(get_marketplace_product_service),
):
    products = _product_action(
        lambda: marketplace.list_my_products(
            seller_id=session.user_id,
            limit=limit,
            offset=offset,
        )
    )
    return {"products": [_product_view(product) for product in products]}


@router.get("/products/{product_id}")
def get_marketplace_product(
    product_id: UUID,
    _session=Depends(get_current_session),
    marketplace=Depends(get_marketplace_product_service),
):
    product = _product_action(
        lambda: marketplace.get_product(product_id=str(product_id))
    )
    return {"product": _product_view(product)}


@router.post("/products", status_code=201)
def create_marketplace_product(
    payload: ProductCreateRequest,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    marketplace=Depends(get_marketplace_product_service),
):
    product = _product_action(
        lambda: marketplace.create_product(
            seller_id=session.user_id,
            values=payload.model_dump(),
        )
    )
    return {"product": _product_view(product)}


@router.patch("/products/{product_id}")
def update_marketplace_product(
    product_id: UUID,
    payload: ProductUpdateRequest,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    marketplace=Depends(get_marketplace_product_service),
):
    product = _product_action(
        lambda: marketplace.update_product(
            product_id=str(product_id),
            seller_id=session.user_id,
            values=payload.model_dump(exclude_unset=True),
        )
    )
    return {"product": _product_view(product)}


@router.post("/products/{product_id}/images", status_code=201)
async def upload_marketplace_product_image(
    product_id: UUID,
    file: UploadFile = File(...),
    alt_text: str | None = Form(default=None, max_length=250),
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    marketplace=Depends(get_marketplace_product_service),
):
    try:
        content = await file.read(MAX_PRODUCT_IMAGE_BYTES + 1)
    finally:
        await file.close()

    if len(content) > MAX_PRODUCT_IMAGE_BYTES:
        raise HTTPException(
            status_code=413,
            detail="Product image must not exceed 5 MiB.",
        )

    image = _product_action(
        lambda: marketplace.add_product_image(
            product_id=str(product_id),
            seller_id=session.user_id,
            filename=file.filename or "",
            content=content,
            alt_text=alt_text,
        )
    )

    return {
        "image": {
            "image_id": str(image["image_id"]),
            "url": (
                f"/api/v1/marketplace/products/{product_id}"
                f"/images/{image['image_id']}"
            ),
            "alt_text": image.get("alt_text"),
            "display_order": image["display_order"],
        }
    }


@router.get("/products/{product_id}/images/{image_id}")
def get_marketplace_product_image(
    product_id: UUID,
    image_id: UUID,
    session=Depends(get_current_session),
    marketplace=Depends(get_marketplace_product_service),
):
    image = _product_action(
        lambda: marketplace.get_product_image_for_viewer(
            product_id=str(product_id),
            image_id=str(image_id),
            viewer_id=session.user_id,
        )
    )
    content = _product_action(
        lambda: marketplace.read_product_image(
            storage_path=image["storage_path"],
        )
    )

    return Response(
        content=content,
        media_type="image/webp",
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": 'inline; filename="product-image.webp"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete("/products/{product_id}/images/{image_id}")
def delete_marketplace_product_image(
    product_id: UUID,
    image_id: UUID,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    marketplace=Depends(get_marketplace_product_service),
):
    _product_action(
        lambda: marketplace.delete_product_image(
            product_id=str(product_id),
            seller_id=session.user_id,
            image_id=str(image_id),
        )
    )
    return {"deleted": True}


@router.post("/products/{product_id}/publish")
def publish_marketplace_product(
    product_id: UUID,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    marketplace=Depends(get_marketplace_product_service),
):
    product = _product_action(
        lambda: marketplace.publish_product(
            product_id=str(product_id),
            seller_id=session.user_id,
        )
    )
    return {"product": _product_view(product)}


@router.post("/products/{product_id}/archive")
def archive_marketplace_product(
    product_id: UUID,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    marketplace=Depends(get_marketplace_product_service),
):
    product = _product_action(
        lambda: marketplace.archive_product(
            product_id=str(product_id),
            seller_id=session.user_id,
        )
    )
    return {"product": _product_view(product)}
