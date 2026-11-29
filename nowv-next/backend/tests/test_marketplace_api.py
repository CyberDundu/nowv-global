from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import (
    get_current_session,
    get_marketplace_service,
    require_marketplace_reviewer,
    require_trusted_origin,
)
from app.main import app
from app.services.marketplace import (
    InvalidMarketplaceInputError,
    SellerApplicationConflictError,
    SellerApplicationNotFoundError,
)


USER_ID = "NOWV-API1234"
REVIEWER_ID = "NOWV-STAFF001"


class FakeMarketplaceService:
    def __init__(self):
        self.application = {
            "user_id": USER_ID,
            "seller_type": "individual",
            "shop_name": "Test Shop",
            "legal_name": "Test Person",
            "country": "Nigeria",
            "status": "pending",
            "reviewer_notes": "Private internal note",
            "reviewed_by": None,
            "reviewed_at": None,
            "rejection_reason": None,
            "created_at": "2026-11-28T05:00:00+00:00",
            "updated_at": "2026-11-28T05:00:00+00:00",
        }
        self.submit_calls = []
        self.approve_calls = []
        self.reject_calls = []
        self.pending_calls = []
        self.submit_error = None
        self.approve_error = None
        self.reject_error = None

    def get_my_application(self, *, user_id):
        assert user_id == USER_ID
        return self.application

    def submit_application(self, *, user_id, values):
        self.submit_calls.append({
            "user_id": user_id,
            "values": values,
        })
        if self.submit_error:
            raise self.submit_error
        return {
            **values,
            "user_id": user_id,
            "status": "pending",
            "reviewer_notes": None,
            "reviewed_by": None,
            "reviewed_at": None,
        }

    def list_pending(self, *, limit=50):
        self.pending_calls.append(limit)
        return [self.application]

    def approve(self, *, user_id, reviewer_id, reviewer_notes=None):
        self.approve_calls.append({
            "user_id": user_id,
            "reviewer_id": reviewer_id,
            "reviewer_notes": reviewer_notes,
        })
        if self.approve_error:
            raise self.approve_error
        return {
            **self.application,
            "user_id": user_id,
            "status": "approved",
            "reviewed_by": reviewer_id,
            "reviewer_notes": reviewer_notes,
        }

    def reject(
        self,
        *,
        user_id,
        reviewer_id,
        rejection_reason,
        reviewer_notes=None,
    ):
        self.reject_calls.append({
            "user_id": user_id,
            "reviewer_id": reviewer_id,
            "rejection_reason": rejection_reason,
            "reviewer_notes": reviewer_notes,
        })
        if self.reject_error:
            raise self.reject_error
        return {
            **self.application,
            "user_id": user_id,
            "status": "rejected",
            "reviewed_by": reviewer_id,
            "rejection_reason": rejection_reason,
            "reviewer_notes": reviewer_notes,
        }


@pytest.fixture
def client():
    service = FakeMarketplaceService()
    session = SimpleNamespace(user_id=USER_ID)

    app.dependency_overrides[get_current_session] = lambda: session
    app.dependency_overrides[get_marketplace_service] = lambda: service
    app.dependency_overrides[require_trusted_origin] = lambda: None
    app.dependency_overrides[require_marketplace_reviewer] = lambda: None

    with TestClient(app) as test_client:
        yield test_client, service, session

    app.dependency_overrides.clear()


def application_payload():
    return {
        "seller_type": "individual",
        "shop_name": "Test Shop",
        "shop_description": "A test shop",
        "legal_name": "Test Person",
        "company_registration_number": None,
        "country": "Nigeria",
        "city": "Kano",
        "business_address": None,
        "contact_email": "seller@example.com",
        "contact_phone": None,
        "website_url": None,
    }


def test_get_my_application_hides_internal_reviewer_fields(client):
    test_client, service, _ = client

    response = test_client.get(
        "/api/v1/marketplace/seller-application"
    )

    assert response.status_code == 200
    application = response.json()["application"]
    assert application["user_id"] == USER_ID
    assert application["status"] == "pending"
    assert "reviewer_notes" not in application
    assert "reviewed_by" not in application
    assert "reviewed_at" not in application


def test_submit_application_uses_authenticated_user(client):
    test_client, service, _ = client

    response = test_client.post(
        "/api/v1/marketplace/seller-application",
        json=application_payload(),
    )

    assert response.status_code == 201
    assert response.json()["application"]["user_id"] == USER_ID
    assert service.submit_calls[0]["user_id"] == USER_ID
    assert service.submit_calls[0]["values"]["shop_name"] == "Test Shop"


def test_submit_application_rejects_client_supplied_user_id(client):
    test_client, service, _ = client
    payload = application_payload()
    payload["user_id"] = "NOWV-ATTACKER"

    response = test_client.post(
        "/api/v1/marketplace/seller-application",
        json=payload,
    )

    assert response.status_code == 422
    assert service.submit_calls == []


def test_submit_application_maps_duplicate_to_conflict(client):
    test_client, service, _ = client
    service.submit_error = SellerApplicationConflictError(
        "A seller application already exists."
    )

    response = test_client.post(
        "/api/v1/marketplace/seller-application",
        json=application_payload(),
    )

    assert response.status_code == 409


def test_submit_application_maps_invalid_input(client):
    test_client, service, _ = client
    service.submit_error = InvalidMarketplaceInputError(
        "Invalid seller input."
    )

    response = test_client.post(
        "/api/v1/marketplace/seller-application",
        json=application_payload(),
    )

    assert response.status_code == 422


def test_reviewer_queue_includes_internal_fields(client):
    test_client, service, _ = client

    response = test_client.get(
        "/api/v1/marketplace/review/applications",
        params={"limit": 20},
    )

    assert response.status_code == 200
    application = response.json()["applications"][0]
    assert application["reviewer_notes"] == "Private internal note"
    assert service.pending_calls == [20]


def test_reviewer_queue_enforces_limit(client):
    test_client, service, _ = client

    response = test_client.get(
        "/api/v1/marketplace/review/applications",
        params={"limit": 101},
    )

    assert response.status_code == 422
    assert service.pending_calls == []


def test_approve_uses_authenticated_reviewer_id(client):
    test_client, service, session = client
    session.user_id = REVIEWER_ID

    response = test_client.post(
        f"/api/v1/marketplace/review/applications/{USER_ID}/approve",
        json={"reviewer_notes": "Documents checked."},
    )

    assert response.status_code == 200
    assert response.json()["application"]["status"] == "approved"
    assert service.approve_calls == [{
        "user_id": USER_ID,
        "reviewer_id": REVIEWER_ID,
        "reviewer_notes": "Documents checked.",
    }]


def test_reject_uses_authenticated_reviewer_id(client):
    test_client, service, session = client
    session.user_id = REVIEWER_ID

    response = test_client.post(
        f"/api/v1/marketplace/review/applications/{USER_ID}/reject",
        json={
            "rejection_reason": "Please provide the registration document.",
            "reviewer_notes": "Registration evidence missing.",
        },
    )

    assert response.status_code == 200
    assert response.json()["application"]["status"] == "rejected"
    assert service.reject_calls == [{
        "user_id": USER_ID,
        "reviewer_id": REVIEWER_ID,
        "rejection_reason": "Please provide the registration document.",
        "reviewer_notes": "Registration evidence missing.",
    }]


def test_approve_maps_missing_or_reviewed_application_to_404(client):
    test_client, service, session = client
    session.user_id = REVIEWER_ID
    service.approve_error = SellerApplicationNotFoundError(
        "Application not found or it has already been reviewed."
    )

    response = test_client.post(
        f"/api/v1/marketplace/review/applications/{USER_ID}/approve",
        json={},
    )

    assert response.status_code == 404


def test_reject_maps_blank_reason_to_422(client):
    test_client, service, session = client
    session.user_id = REVIEWER_ID
    service.reject_error = InvalidMarketplaceInputError(
        "A rejection reason is required."
    )

    response = test_client.post(
        f"/api/v1/marketplace/review/applications/{USER_ID}/reject",
        json={"rejection_reason": "   "},
    )

    assert response.status_code == 422
