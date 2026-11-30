from __future__ import annotations

import os
import secrets
import subprocess
from threading import Lock
from urllib.parse import urlsplit

import pytest

if os.getenv("NOWV_RUN_SUPABASE_INTEGRATION") != "1":
    pytest.skip(
        "Set NOWV_RUN_SUPABASE_INTEGRATION=1 to enable local Supabase tests.",
        allow_module_level=True,
    )

from fastapi.testclient import TestClient

from app.api.dependencies import get_email_verification_service
from app.core.config import settings
from app.core.supabase import create_supabase_client
from app.main import app
from app.repositories.supabase_auth import SupabaseAuthRepository
from app.services.email_verification import EmailVerificationService
from app.services.rate_limits import RateLimitService


_verification_tokens: dict[str, str] = {}
_verification_lock = Lock()


@pytest.fixture(autouse=True)
def integration_email_verification():
    class CapturingDelivery:
        def send_verification_email(self, *, recipient, token):
            with _verification_lock:
                _verification_tokens[recipient.lower()] = token

    def get_test_verification_service():
        repository = SupabaseAuthRepository(create_supabase_client(settings))
        return EmailVerificationService(repository, CapturingDelivery())

    _verification_tokens.clear()
    app.dependency_overrides[get_email_verification_service] = (
        get_test_verification_service
    )
    yield
    app.dependency_overrides.pop(get_email_verification_service, None)
    _verification_tokens.clear()


@pytest.fixture(autouse=True)
def integration_rate_limits(monkeypatch):
    monkeypatch.setattr(
        RateLimitService,
        "LIMITS",
        {
            "auth_login": (1000, 60),
            "auth_register": (1000, 3600),
            "auth_verify_email": (1000, 3600),
        },
    )


def _trusted_origin() -> str:
    return "http" + "://" + "localhost:3000"


def _register_and_verify(client, username: str, password: str) -> None:
    email = username + "@example.com"
    origin = _trusted_origin()

    registered = client.post(
        "/api/v1/auth/register",
        json={
            "username": username,
            "email": email,
            "display_name": "Marketplace Integration Tester",
            "preferred_lang": "English",
            "password": password,
        },
        headers={"Origin": origin},
    )
    assert registered.status_code == 201, registered.text

    with _verification_lock:
        token = _verification_tokens.get(email.lower())

    assert token, f"No verification email was captured for {email}."

    verified = client.post(
        "/api/v1/auth/verify-email",
        json={"token": token},
        headers={"Origin": origin},
    )
    assert verified.status_code == 200, verified.text


def _login(client, username: str, password: str) -> None:
    response = client.post(
        "/api/v1/auth/login",
        json={"identifier": username, "password": password},
        headers={"Origin": _trusted_origin()},
    )
    assert response.status_code == 200, response.text


def _application_payload(shop_name: str) -> dict:
    return {
        "seller_type": "individual",
        "shop_name": shop_name,
        "shop_description": "Local marketplace integration test shop",
        "legal_name": "Integration Test Owner",
        "country": "Nigeria",
        "city": "Kano",
        "business_address": "Integration Test Address",
        "contact_email": "seller@example.com",
        "contact_phone": "+2348000000000",
        "website_url": None,
    }


def test_seller_application_review_and_resubmission_persist_in_local_supabase(
    monkeypatch,
):
    assert settings.environment == "test"
    assert settings.supabase_configured

    api_host = urlsplit(settings.supabase_url).hostname
    db_url = os.environ["NOWV_TEST_DATABASE_URL"]
    db_host = urlsplit(db_url).hostname
    psql = os.environ["NOWV_TEST_PSQL_BIN"]

    assert api_host in {"127.0.0.1", "localhost"}
    assert db_host in {"127.0.0.1", "localhost"}
    assert _trusted_origin() in settings.trusted_origins

    usernames = [
        "mpit_" + secrets.token_hex(7)
        for _ in range(3)
    ]
    applicant_a, applicant_b, reviewer = usernames
    password = "NowV-Local-Marketplace-2026!"

    quoted_usernames = ", ".join(f"'{username}'" for username in usernames)
    cleanup_sql = (
        "DELETE FROM public.nowv_marketplace_seller_applications "
        "WHERE user_id IN ("
        "SELECT nowv_id FROM public.nowv_users "
        f"WHERE username IN ({quoted_usernames})) "
        "OR reviewed_by IN ("
        "SELECT nowv_id FROM public.nowv_users "
        f"WHERE username IN ({quoted_usernames}));\n"
        "DELETE FROM public.nowv_user_sessions "
        "WHERE user_id IN ("
        "SELECT nowv_id FROM public.nowv_users "
        f"WHERE username IN ({quoted_usernames}));\n"
        "DELETE FROM public.nowv_users "
        f"WHERE username IN ({quoted_usernames});\n"
    )

    original_reviewer_ids = settings.marketplace_reviewer_ids
    db = create_supabase_client(settings)

    try:
        with (
            TestClient(app, client=("127.0.0.1", 12451)) as registrar,
            TestClient(app, client=("127.0.0.1", 12452)) as client_a,
            TestClient(app, client=("127.0.0.1", 12453)) as client_b,
            TestClient(app, client=("127.0.0.1", 12454)) as reviewer_client,
        ):
            for username in usernames:
                _register_and_verify(registrar, username, password)

            rows = (
                db.table("nowv_users")
                .select("nowv_id,username")
                .in_("username", usernames)
                .execute()
                .data
            )
            assert isinstance(rows, list) and len(rows) == 3

            user_ids = {row["username"]: row["nowv_id"] for row in rows}
            applicant_a_id = user_ids[applicant_a]
            applicant_b_id = user_ids[applicant_b]
            reviewer_id = user_ids[reviewer]

            # Only the test reviewer is authorized for this test.
            monkeypatch.setattr(
                settings,
                "marketplace_reviewer_ids",
                reviewer_id,
            )

            _login(client_a, applicant_a, password)
            _login(client_b, applicant_b, password)
            _login(reviewer_client, reviewer, password)

            base = "/api/v1/marketplace"
            origin_headers = {"Origin": _trusted_origin()}

            # Applicants have no access to the reviewer queue.
            forbidden_queue = client_a.get(
                f"{base}/review/applications"
            )
            assert forbidden_queue.status_code == 403, forbidden_queue.text

            # A new applicant has no application yet.
            initial = client_a.get(f"{base}/seller-application")
            assert initial.status_code == 200, initial.text
            assert initial.json()["application"] is None

            # Submit the first seller application.
            submitted_a = client_a.post(
                f"{base}/seller-application",
                json=_application_payload("Integration Shop A"),
                headers=origin_headers,
            )
            assert submitted_a.status_code == 201, submitted_a.text

            application_a = submitted_a.json()["application"]
            assert application_a["user_id"] == applicant_a_id
            assert application_a["status"] == "pending"
            assert application_a["shop_name"] == "Integration Shop A"

            # A pending application cannot be submitted again.
            duplicate = client_a.post(
                f"{base}/seller-application",
                json=_application_payload("Duplicate Shop"),
                headers=origin_headers,
            )
            assert duplicate.status_code == 409, duplicate.text

            # Submit a second application so the reviewer can approve it.
            submitted_b = client_b.post(
                f"{base}/seller-application",
                json=_application_payload("Integration Shop B"),
                headers=origin_headers,
            )
            assert submitted_b.status_code == 201, submitted_b.text
            assert submitted_b.json()["application"]["status"] == "pending"

            # The reviewer sees both pending applications.
            queue = reviewer_client.get(
                f"{base}/review/applications",
                params={"limit": 10},
            )
            assert queue.status_code == 200, queue.text

            queued_by_id = {
                item["user_id"]: item
                for item in queue.json()["applications"]
            }
            assert applicant_a_id in queued_by_id
            assert applicant_b_id in queued_by_id

            # Reject the first applicant and record private reviewer notes.
            rejected = reviewer_client.post(
                f"{base}/review/applications/{applicant_a_id}/reject",
                json={
                    "rejection_reason": "Please provide corrected shop details.",
                    "reviewer_notes": "Integration test internal rejection note.",
                },
                headers=origin_headers,
            )
            assert rejected.status_code == 200, rejected.text

            rejected_application = rejected.json()["application"]
            assert rejected_application["status"] == "rejected"
            assert rejected_application["reviewed_by"] == reviewer_id
            assert rejected_application["reviewed_at"] is not None
            assert rejected_application["rejection_reason"] == (
                "Please provide corrected shop details."
            )
            assert rejected_application["reviewer_notes"] == (
                "Integration test internal rejection note."
            )

            # The applicant can see the rejection reason, but not internal notes.
            applicant_view = client_a.get(
                f"{base}/seller-application"
            )
            assert applicant_view.status_code == 200, applicant_view.text

            applicant_application = applicant_view.json()["application"]
            assert applicant_application["status"] == "rejected"
            assert applicant_application["rejection_reason"] == (
                "Please provide corrected shop details."
            )
            assert "reviewer_notes" not in applicant_application
            assert "reviewed_by" not in applicant_application
            assert "reviewed_at" not in applicant_application

            # Resubmission replaces the application details and clears review data.
            corrected_payload = _application_payload(
                "Corrected Integration Shop A"
            )
            corrected_payload["shop_description"] = (
                "Corrected description after review"
            )

            resubmitted = client_a.post(
                f"{base}/seller-application",
                json=corrected_payload,
                headers=origin_headers,
            )
            assert resubmitted.status_code == 201, resubmitted.text

            corrected_application = resubmitted.json()["application"]
            assert corrected_application["user_id"] == applicant_a_id
            assert corrected_application["status"] == "pending"
            assert corrected_application["shop_name"] == (
                "Corrected Integration Shop A"
            )
            assert corrected_application["shop_description"] == (
                "Corrected description after review"
            )
            assert corrected_application["rejection_reason"] is None
            assert "reviewer_notes" not in corrected_application

            # The reviewer can approve the second applicant.
            approved = reviewer_client.post(
                f"{base}/review/applications/{applicant_b_id}/approve",
                json={"reviewer_notes": "Integration approval note."},
                headers=origin_headers,
            )
            assert approved.status_code == 200, approved.text

            approved_application = approved.json()["application"]
            assert approved_application["status"] == "approved"
            assert approved_application["reviewed_by"] == reviewer_id
            assert approved_application["reviewed_at"] is not None
            assert approved_application["reviewer_notes"] == (
                "Integration approval note."
            )

            # Confirm final persisted state directly in the local database.
            persisted = (
                db.table("nowv_marketplace_seller_applications")
                .select(
                    "user_id,status,shop_name,rejection_reason,"
                    "reviewer_notes,reviewed_by,reviewed_at"
                )
                .in_("user_id", [applicant_a_id, applicant_b_id])
                .execute()
                .data
            )
            persisted_by_id = {
                item["user_id"]: item for item in persisted
            }

            assert len(persisted_by_id) == 2

            persisted_a = persisted_by_id[applicant_a_id]
            assert persisted_a["status"] == "pending"
            assert persisted_a["shop_name"] == (
                "Corrected Integration Shop A"
            )
            assert persisted_a["rejection_reason"] is None
            assert persisted_a["reviewer_notes"] is None
            assert persisted_a["reviewed_by"] is None
            assert persisted_a["reviewed_at"] is None

            persisted_b = persisted_by_id[applicant_b_id]
            assert persisted_b["status"] == "approved"
            assert persisted_b["reviewed_by"] == reviewer_id
            assert persisted_b["reviewed_at"] is not None
            assert persisted_b["reviewer_notes"] == (
                "Integration approval note."
            )

    finally:
        settings.marketplace_reviewer_ids = original_reviewer_ids

        cleanup = subprocess.run(
            [
                psql,
                "-d",
                db_url,
                "-X",
                "-v",
                "ON_ERROR_STOP=1",
                "-c",
                cleanup_sql,
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if cleanup.returncode != 0:
            pytest.fail(
                "Marketplace integration cleanup failed: "
                + cleanup.stderr
            )


def test_marketplace_product_lifecycle_and_image_access_in_local_supabase(
    monkeypatch,
    tmp_path,
):
    from io import BytesIO

    from PIL import Image

    from app.api.dependencies import _create_product_image_storage

    assert settings.environment == "test"
    assert settings.supabase_configured

    api_host = urlsplit(settings.supabase_url).hostname
    db_url = os.environ["NOWV_TEST_DATABASE_URL"]
    db_host = urlsplit(db_url).hostname
    psql = os.environ["NOWV_TEST_PSQL_BIN"]

    assert api_host in {"127.0.0.1", "localhost"}
    assert db_host in {"127.0.0.1", "localhost"}
    assert _trusted_origin() in settings.trusted_origins

    seller, buyer = [
        "mpit_" + secrets.token_hex(7)
        for _ in range(2)
    ]
    usernames = [seller, buyer]
    password = "NowV-Local-Marketplace-2026!"
    quoted_usernames = ", ".join(
        f"'{username}'" for username in usernames
    )

    cleanup_sql = (
        "DELETE FROM public.nowv_marketplace_products "
        "WHERE seller_id IN ("
        "SELECT nowv_id FROM public.nowv_users "
        f"WHERE username IN ({quoted_usernames}));\n"
        "DELETE FROM public.nowv_marketplace_seller_applications "
        "WHERE user_id IN ("
        "SELECT nowv_id FROM public.nowv_users "
        f"WHERE username IN ({quoted_usernames})) "
        "OR reviewed_by IN ("
        "SELECT nowv_id FROM public.nowv_users "
        f"WHERE username IN ({quoted_usernames}));\n"
        "DELETE FROM public.nowv_user_sessions "
        "WHERE user_id IN ("
        "SELECT nowv_id FROM public.nowv_users "
        f"WHERE username IN ({quoted_usernames}));\n"
        "DELETE FROM public.nowv_users "
        f"WHERE username IN ({quoted_usernames});\n"
    )

    original_reviewer_ids = settings.marketplace_reviewer_ids
    monkeypatch.setenv(
        "NOWV_PRODUCT_IMAGE_DIR",
        str(tmp_path / "private-product-images"),
    )
    _create_product_image_storage.cache_clear()

    db = create_supabase_client(settings)

    try:
        with (
            TestClient(app, client=("127.0.0.1", 12461)) as registrar,
            TestClient(app, client=("127.0.0.1", 12462)) as seller_client,
            TestClient(app, client=("127.0.0.1", 12463)) as buyer_client,
        ):
            for username in usernames:
                _register_and_verify(registrar, username, password)

            rows = (
                db.table("nowv_users")
                .select("nowv_id,username")
                .in_("username", usernames)
                .execute()
                .data
            )
            assert isinstance(rows, list) and len(rows) == 2

            user_ids = {
                row["username"]: row["nowv_id"]
                for row in rows
            }
            seller_id = user_ids[seller]
            buyer_id = user_ids[buyer]

            # The buyer is the reviewer for this isolated integration test.
            monkeypatch.setattr(
                settings,
                "marketplace_reviewer_ids",
                buyer_id,
            )

            _login(seller_client, seller, password)
            _login(buyer_client, buyer, password)

            base = "/api/v1/marketplace"
            origin_headers = {"Origin": _trusted_origin()}

            # An unapproved account cannot create a listing.
            product_payload = {
                "name": "Integration Test Cotton Fabric",
                "description": "A product created by the marketplace E2E test.",
                "price": "12.50",
                "currency": "USD",
                "available_quantity": 25,
                "availability_status": "in_stock",
            }

            unauthorized_create = buyer_client.post(
                f"{base}/products",
                json=product_payload,
                headers=origin_headers,
            )
            assert unauthorized_create.status_code == 403

            # Submit and approve the seller application.
            application = seller_client.post(
                f"{base}/seller-application",
                json=_application_payload("Product Integration Shop"),
                headers=origin_headers,
            )
            assert application.status_code == 201, application.text
            assert application.json()["application"]["status"] == "pending"

            approval = buyer_client.post(
                f"{base}/review/applications/{seller_id}/approve",
                json={"reviewer_notes": "Product integration approval."},
                headers=origin_headers,
            )
            assert approval.status_code == 200, approval.text
            assert approval.json()["application"]["status"] == "approved"

            # Create a draft listing.
            created = seller_client.post(
                f"{base}/products",
                json=product_payload,
                headers=origin_headers,
            )
            assert created.status_code == 201, created.text

            product = created.json()["product"]
            product_id = product["product_id"]

            assert product["seller_id"] == seller_id
            assert product["name"] == product_payload["name"]
            assert product["price"] == 12.5
            assert product["status"] == "draft"
            assert product["images"] == []

            # A draft cannot be published before it has an image.
            publish_without_image = seller_client.post(
                f"{base}/products/{product_id}/publish",
                headers=origin_headers,
            )
            assert publish_without_image.status_code == 409

            # Generate a real JPEG and upload it through the API.
            image_buffer = BytesIO()
            Image.new("RGB", (32, 32), (20, 120, 180)).save(
                image_buffer,
                format="JPEG",
            )
            image_bytes = image_buffer.getvalue()

            uploaded = seller_client.post(
                f"{base}/products/{product_id}/images",
                data={"alt_text": "Blue cotton fabric sample"},
                files={
                    "file": (
                        "fabric.jpg",
                        image_bytes,
                        "image/jpeg",
                    )
                },
                headers=origin_headers,
            )
            assert uploaded.status_code == 201, uploaded.text

            image = uploaded.json()["image"]
            image_id = image["image_id"]
            image_url = image["url"]

            assert image["alt_text"] == "Blue cotton fabric sample"
            assert image["display_order"] == 0

            # The owner can retrieve a draft image; another user cannot.
            owner_draft_image = seller_client.get(image_url)
            assert owner_draft_image.status_code == 200
            assert owner_draft_image.headers["content-type"] == "image/webp"
            assert owner_draft_image.content.startswith(b"RIFF")
            assert owner_draft_image.content[8:12] == b"WEBP"

            buyer_draft_image = buyer_client.get(image_url)
            assert buyer_draft_image.status_code == 404

            # Publish the listing.
            published = seller_client.post(
                f"{base}/products/{product_id}/publish",
                headers=origin_headers,
            )
            assert published.status_code == 200, published.text
            assert published.json()["product"]["status"] == "active"

            # The buyer can discover the active product.
            catalog = buyer_client.get(
                f"{base}/products",
                params={"q": "Integration Test Cotton Fabric"},
            )
            assert catalog.status_code == 200, catalog.text

            matching = [
                item for item in catalog.json()["products"]
                if item["product_id"] == product_id
            ]
            assert len(matching) == 1

            public_product = matching[0]
            assert public_product["seller_id"] == seller_id
            assert public_product["status"] == "active"
            assert public_product["seller"]["shop_name"] == (
                "Product Integration Shop"
            )
            assert len(public_product["images"]) == 1
            assert public_product["images"][0]["image_id"] == image_id

            # Active product images are available to authenticated buyers.
            buyer_public_image = buyer_client.get(image_url)
            assert buyer_public_image.status_code == 200
            assert buyer_public_image.content == owner_draft_image.content

            # Establish the seller's incoming-feed baseline before sharing.
            seller_baseline = seller_client.get(
                "/api/v1/messaging/incoming-messages"
            )
            assert seller_baseline.status_code == 200, seller_baseline.text
            seller_baseline_time = seller_baseline.json()["server_time"]

            # Start a direct buyer-to-seller conversation and share the
            # published product through the dedicated product-share endpoint.
            conversation_response = buyer_client.post(
                "/api/v1/messaging/conversations",
                json={"other_user_id": seller_id},
                headers=origin_headers,
            )
            assert conversation_response.status_code == 201, (
                conversation_response.text
            )
            conversation_id = conversation_response.json()[
                "conversation"
            ]["conversation_id"]

            shared_response = buyer_client.post(
                f"/api/v1/messaging/conversations/{conversation_id}/product-shares",
                json={"product_id": product_id},
                headers=origin_headers,
            )
            assert shared_response.status_code == 201, shared_response.text
            shared_message = shared_response.json()["message"]
            message_id = shared_message["message_id"]
            assert shared_message["sender_id"] == buyer_id
            assert shared_message["conversation_id"] == conversation_id
            assert shared_message["message_type"] == "product"
            snapshot = shared_message["shared_product_snapshot"]

            # The snapshot contains public fields only, never private storage
            # paths or image metadata.
            assert set(snapshot) == {
                "product_id",
                "name",
                "description",
                "price",
                "currency",
                "available_quantity",
                "availability_status",
                "images",
                "seller",
            }
            assert snapshot["product_id"] == product_id
            assert snapshot["name"] == product_payload["name"]
            assert snapshot["description"] == product_payload["description"]
            assert float(snapshot["price"]) == public_product["price"]
            assert snapshot["currency"] == product_payload["currency"]
            assert snapshot["available_quantity"] == 25
            assert snapshot["availability_status"] == "in_stock"

            assert len(snapshot["images"]) == 1
            snapshot_image = snapshot["images"][0]
            assert snapshot_image == {
                "image_id": image_id,
                "url": image_url,
                "alt_text": "Blue cotton fabric sample",
                "display_order": 0,
            }
            assert set(snapshot_image) == {
                "image_id",
                "url",
                "alt_text",
                "display_order",
            }

            snapshot_seller = snapshot["seller"]
            assert set(snapshot_seller) == {
                "user_id",
                "username",
                "display_name",
                "shop_name",
                "shop_description",
                "country",
                "city",
            }
            assert snapshot_seller["user_id"] == seller_id
            assert snapshot_seller["username"] == seller
            assert snapshot_seller["shop_name"] == "Product Integration Shop"

            # Both conversation participants receive the same persisted
            # snapshot in their message history.
            for participant_client in (buyer_client, seller_client):
                history = participant_client.get(
                    f"/api/v1/messaging/conversations/{conversation_id}/messages"
                )
                assert history.status_code == 200, history.text
                matching_messages = [
                    item for item in history.json()["messages"]
                    if item["message_id"] == message_id
                ]
                assert len(matching_messages) == 1
                assert matching_messages[0]["message_type"] == "product"
                assert (
                    matching_messages[0]["shared_product_snapshot"] == snapshot
                )

            # The seller's incoming feed must serialize the product snapshot
            # returned by the database RPC.
            incoming_seller = seller_client.get(
                "/api/v1/messaging/incoming-messages",
                params={
                    "after_created_at": seller_baseline_time,
                    "after_message_id": "00000000-0000-0000-0000-000000000000",
                },
            )
            assert incoming_seller.status_code == 200, incoming_seller.text
            incoming_matches = [
                item
                for item in incoming_seller.json()["messages"]
                if item["message_id"] == message_id
            ]
            assert len(incoming_matches) == 1
            assert incoming_matches[0]["message_type"] == "product"
            assert incoming_matches[0]["shared_product_snapshot"] == snapshot

            # A buyer cannot edit or archive another seller's product.
            buyer_update = buyer_client.patch(
                f"{base}/products/{product_id}",
                json={"name": "Unauthorized product edit"},
                headers=origin_headers,
            )
            assert buyer_update.status_code == 403

            buyer_archive = buyer_client.post(
                f"{base}/products/{product_id}/archive",
                headers=origin_headers,
            )
            assert buyer_archive.status_code == 403

            # The seller can archive the product.
            archived = seller_client.post(
                f"{base}/products/{product_id}/archive",
                headers=origin_headers,
            )
            assert archived.status_code == 200, archived.text
            assert archived.json()["product"]["status"] == "archived"

            # Archived products and their images are no longer public.
            hidden_product = buyer_client.get(
                f"{base}/products/{product_id}"
            )
            assert hidden_product.status_code == 404

            hidden_image = buyer_client.get(image_url)
            assert hidden_image.status_code == 404

            # Archiving the listing must not erase the historical product
            # message or alter its immutable snapshot for either participant.
            for participant_client in (buyer_client, seller_client):
                archived_history = participant_client.get(
                    f"/api/v1/messaging/conversations/{conversation_id}/messages"
                )
                assert archived_history.status_code == 200, (
                    archived_history.text
                )
                archived_matches = [
                    item
                    for item in archived_history.json()["messages"]
                    if item["message_id"] == message_id
                ]
                assert len(archived_matches) == 1
                assert archived_matches[0]["message_type"] == "product"
                assert (
                    archived_matches[0]["shared_product_snapshot"] == snapshot
                )

            # The owner retains access to the archived image.
            owner_archived_image = seller_client.get(image_url)
            assert owner_archived_image.status_code == 200
            assert owner_archived_image.content == owner_draft_image.content

            # Verify persisted database state and image metadata.
            persisted_product = (
                db.table("nowv_marketplace_products")
                .select(
                    "product_id,seller_id,name,status,price,currency,"
                    "available_quantity,availability_status"
                )
                .eq("product_id", product_id)
                .single()
                .execute()
                .data
            )
            assert persisted_product["seller_id"] == seller_id
            assert persisted_product["status"] == "archived"
            assert persisted_product["price"] == 12.5

            persisted_images = (
                db.table("nowv_marketplace_product_images")
                .select(
                    "image_id,product_id,storage_path,mime_type,size_bytes"
                )
                .eq("product_id", product_id)
                .execute()
                .data
            )
            assert len(persisted_images) == 1
            assert persisted_images[0]["image_id"] == image_id
            assert persisted_images[0]["mime_type"] == "image/webp"
            assert persisted_images[0]["storage_path"].endswith(".webp")

    finally:
        _create_product_image_storage.cache_clear()
        settings.marketplace_reviewer_ids = original_reviewer_ids

        cleanup = subprocess.run(
            [
                psql,
                "-d",
                db_url,
                "-X",
                "-v",
                "ON_ERROR_STOP=1",
                "-c",
                cleanup_sql,
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if cleanup.returncode != 0:
            pytest.fail(
                "Marketplace product integration cleanup failed: "
                + cleanup.stderr
            )
