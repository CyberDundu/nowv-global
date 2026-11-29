from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.dependencies import (
    get_current_session,
    get_marketplace_service,
    require_marketplace_reviewer,
    require_trusted_origin,
)
from app.api.schemas import (
    ApproveSellerApplicationRequest,
    RejectSellerApplicationRequest,
    SellerApplicationRequest,
)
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
