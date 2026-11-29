import pytest

from app.services.marketplace import (
    InvalidMarketplaceInputError,
    MarketplaceService,
    SellerApplicationConflictError,
    SellerApplicationNotFoundError,
)


class FakeMarketplaceRepository:
    def __init__(self):
        self.application = None
        self.pending = []
        self.reviewed = []

    def get_application(self, user_id):
        return self.application

    def create_application(self, *, user_id, values):
        self.application = {
            **values,
            "user_id": user_id,
            "status": "pending",
        }
        return self.application

    def resubmit_application(self, *, user_id, values):
        if self.application is None or self.application["status"] != "rejected":
            from app.repositories.supabase_marketplace import (
                MarketplaceApplicationConflict,
            )
            raise MarketplaceApplicationConflict("Not rejected.")
        self.application = {
            **values,
            "user_id": user_id,
            "status": "pending",
            "reviewer_notes": None,
            "rejection_reason": None,
        }
        return self.application

    def list_pending_applications(self, *, limit=50):
        return self.pending[:limit]

    def review_application(
        self,
        *,
        user_id,
        reviewer_id,
        status,
        reviewer_notes=None,
        rejection_reason=None,
    ):
        if self.application is None or self.application["status"] != "pending":
            from app.repositories.supabase_marketplace import (
                MarketplaceApplicationNotFound,
            )
            raise MarketplaceApplicationNotFound("Not pending.")
        self.application = {
            **self.application,
            "status": status,
            "reviewed_by": reviewer_id,
            "reviewer_notes": reviewer_notes,
            "rejection_reason": rejection_reason,
        }
        self.reviewed.append(self.application)
        return self.application


def valid_individual():
    return {
        "seller_type": "individual",
        "shop_name": "  Test Shop  ",
        "shop_description": "  Useful products ",
        "legal_name": " Test Person ",
        "company_registration_number": None,
        "country": " Nigeria ",
        "city": " Kano ",
        "business_address": None,
        "contact_email": None,
        "contact_phone": None,
        "website_url": None,
    }


def test_submit_creates_pending_application():
    repository = FakeMarketplaceRepository()
    service = MarketplaceService(repository)

    result = service.submit_application(
        user_id="NOWV-TEST001",
        values=valid_individual(),
    )

    assert result["status"] == "pending"
    assert result["shop_name"] == "Test Shop"
    assert result["country"] == "Nigeria"


def test_company_requires_registration_number():
    repository = FakeMarketplaceRepository()
    service = MarketplaceService(repository)
    values = valid_individual()
    values["seller_type"] = "company"

    with pytest.raises(InvalidMarketplaceInputError):
        service.submit_application(
            user_id="NOWV-TEST001",
            values=values,
        )


def test_existing_pending_application_cannot_be_resubmitted():
    repository = FakeMarketplaceRepository()
    repository.application = {"status": "pending"}
    service = MarketplaceService(repository)

    with pytest.raises(SellerApplicationConflictError):
        service.submit_application(
            user_id="NOWV-TEST001",
            values=valid_individual(),
        )


def test_existing_approved_application_cannot_be_resubmitted():
    repository = FakeMarketplaceRepository()
    repository.application = {"status": "approved"}
    service = MarketplaceService(repository)

    with pytest.raises(SellerApplicationConflictError):
        service.submit_application(
            user_id="NOWV-TEST001",
            values=valid_individual(),
        )


def test_rejected_application_can_be_corrected_and_resubmitted():
    repository = FakeMarketplaceRepository()
    repository.application = {
        "user_id": "NOWV-TEST001",
        "status": "rejected",
        "reviewer_notes": "Internal note",
        "rejection_reason": "Please correct the documents.",
    }
    service = MarketplaceService(repository)

    result = service.submit_application(
        user_id="NOWV-TEST001",
        values=valid_individual(),
    )

    assert result["status"] == "pending"
    assert result["reviewer_notes"] is None
    assert result["rejection_reason"] is None


def test_approve_records_reviewer_and_status():
    repository = FakeMarketplaceRepository()
    repository.application = {"user_id": "NOWV-TEST001", "status": "pending"}
    service = MarketplaceService(repository)

    result = service.approve(
        user_id="NOWV-TEST001",
        reviewer_id="NOWV-STAFF001",
        reviewer_notes="Documents checked.",
    )

    assert result["status"] == "approved"
    assert result["reviewed_by"] == "NOWV-STAFF001"
    assert result["reviewer_notes"] == "Documents checked."


def test_reject_requires_nonblank_reason():
    repository = FakeMarketplaceRepository()
    repository.application = {"user_id": "NOWV-TEST001", "status": "pending"}
    service = MarketplaceService(repository)

    with pytest.raises(InvalidMarketplaceInputError):
        service.reject(
            user_id="NOWV-TEST001",
            reviewer_id="NOWV-STAFF001",
            rejection_reason="   ",
        )


def test_reject_records_reason():
    repository = FakeMarketplaceRepository()
    repository.application = {"user_id": "NOWV-TEST001", "status": "pending"}
    service = MarketplaceService(repository)

    result = service.reject(
        user_id="NOWV-TEST001",
        reviewer_id="NOWV-STAFF001",
        rejection_reason="  Missing registration document. ",
    )

    assert result["status"] == "rejected"
    assert result["rejection_reason"] == "Missing registration document."


def test_review_cannot_overwrite_already_reviewed_application():
    repository = FakeMarketplaceRepository()
    repository.application = {"user_id": "NOWV-TEST001", "status": "approved"}
    service = MarketplaceService(repository)

    with pytest.raises(SellerApplicationNotFoundError):
        service.reject(
            user_id="NOWV-TEST001",
            reviewer_id="NOWV-STAFF001",
            rejection_reason="No longer pending.",
        )


def test_pending_queue_respects_limit():
    repository = FakeMarketplaceRepository()
    repository.pending = [{"user_id": f"NOWV-{i}"} for i in range(5)]
    service = MarketplaceService(repository)

    assert len(service.list_pending(limit=2)) == 2
