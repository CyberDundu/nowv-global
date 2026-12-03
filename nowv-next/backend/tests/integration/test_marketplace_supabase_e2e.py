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


def _assert_marketplace_cart_add_locks_cart_before_product(
    *,
    psql: str,
    db_url: str,
    cart_id: str,
    product_id: str,
    add_sql: str,
) -> None:
    """Verify an add RPC waits for the cart before locking its product."""
    from time import monotonic, sleep

    token = secrets.token_hex(6)
    locker_name = "nowv_cart_locker_" + token
    add_name = "nowv_cart_add_" + token

    locker_sql = (
        f"SET application_name = '{locker_name}'; "
        "BEGIN; "
        "SELECT cart_id FROM public.nowv_carts "
        f"WHERE cart_id = '{cart_id}'::UUID FOR UPDATE; "
        "SELECT pg_sleep(8); "
        "COMMIT;"
    )

    locker = subprocess.Popen(
        [
            psql, "-d", db_url, "-X", "-qAt",
            "-v", "ON_ERROR_STOP=1", "-c", locker_sql,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    add_process = None

    try:
        def wait_for_activity(sql: str, process, description: str) -> None:
            deadline = monotonic() + 10
            while monotonic() < deadline:
                if process is not None and process.poll() is not None:
                    stdout, stderr = process.communicate()
                    raise AssertionError(
                        f"{description} exited unexpectedly: "
                        f"stdout={stdout!r}, stderr={stderr!r}"
                    )

                result = subprocess.run(
                    [
                        psql, "-d", db_url, "-X", "-qAt",
                        "-v", "ON_ERROR_STOP=1", "-c", sql,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                assert result.returncode == 0, result.stderr
                if result.stdout.strip() == "t":
                    return
                sleep(0.05)

            raise AssertionError(f"Timed out waiting for {description}.")

        wait_for_activity(
            (
                "SELECT EXISTS (SELECT 1 FROM pg_stat_activity "
                f"WHERE application_name = '{locker_name}' "
                "AND state = 'active' AND wait_event = 'PgSleep');"
            ),
            locker,
            "cart lock-holder to acquire its lock",
        )

        add_process = subprocess.Popen(
            [
                psql, "-d", db_url, "-X", "-qAt",
                "-v", "ON_ERROR_STOP=1", "-c",
                f"SET application_name = '{add_name}'; " + add_sql,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

        wait_for_activity(
            (
                "SELECT EXISTS (SELECT 1 FROM pg_stat_activity "
                f"WHERE application_name = '{add_name}' "
                "AND state = 'active' AND wait_event_type = 'Lock');"
            ),
            add_process,
            "cart add RPC to wait on a database lock",
        )

        # The add RPC should be waiting for the cart, not holding a
        # product lock. This conflicting NOWAIT lock must therefore succeed.
        probe_sql = (
            "BEGIN; "
            "SELECT product_id FROM public.nowv_marketplace_products "
            f"WHERE product_id = '{product_id}'::UUID "
            "FOR UPDATE NOWAIT; "
            "ROLLBACK;"
        )
        probe = subprocess.run(
            [
                psql, "-d", db_url, "-X", "-qAt",
                "-v", "ON_ERROR_STOP=1", "-c", probe_sql,
            ],
            capture_output=True,
            text=True,
            timeout=5,
        )
        assert probe.returncode == 0, (
            "The add RPC locked the product before obtaining the cart lock: "
            + probe.stderr
        )

        add_stdout, add_stderr = add_process.communicate(timeout=20)
        assert add_process.returncode == 0, (
            "Cart add failed after the cart lock was released: " + add_stderr
        )
        assert add_stdout.strip(), "Cart add returned no result."

        _, locker_stderr = locker.communicate(timeout=12)
        assert locker.returncode == 0, locker_stderr

    finally:
        if locker.poll() is None:
            locker.terminate()
            locker.communicate(timeout=10)
        if add_process is not None and add_process.poll() is None:
            add_process.communicate(timeout=20)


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

def test_marketplace_favorites_are_persistent_and_isolated_between_buyers(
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

    seller, buyer_a, buyer_b = [
        "mpfav_" + secrets.token_hex(7)
        for _ in range(3)
    ]
    usernames = [seller, buyer_a, buyer_b]
    quoted_usernames = ", ".join(
        f"'{username}'" for username in usernames
    )
    password = "NowV-Local-Marketplace-2026!"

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
        str(tmp_path / "private-favorite-test-images"),
    )
    _create_product_image_storage.cache_clear()

    db = create_supabase_client(settings)

    try:
        with (
            TestClient(app, client=("127.0.0.1", 12471)) as registrar,
            TestClient(app, client=("127.0.0.1", 12472)) as seller_client,
            TestClient(app, client=("127.0.0.1", 12473)) as buyer_a_client,
            TestClient(app, client=("127.0.0.1", 12474)) as buyer_b_client,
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

            user_ids = {
                row["username"]: row["nowv_id"]
                for row in rows
            }
            seller_id = user_ids[seller]
            buyer_a_id = user_ids[buyer_a]
            buyer_b_id = user_ids[buyer_b]

            # Buyer A is the isolated reviewer for seller approval.
            monkeypatch.setattr(
                settings,
                "marketplace_reviewer_ids",
                buyer_a_id,
            )

            _login(seller_client, seller, password)
            _login(buyer_a_client, buyer_a, password)
            _login(buyer_b_client, buyer_b, password)

            base = "/api/v1/marketplace"
            origin_headers = {"Origin": _trusted_origin()}

            # Create and approve the seller application.
            application = seller_client.post(
                f"{base}/seller-application",
                json=_application_payload("Favourite Integration Shop"),
                headers=origin_headers,
            )
            assert application.status_code == 201, application.text

            approval = buyer_a_client.post(
                f"{base}/review/applications/{seller_id}/approve",
                json={"reviewer_notes": "Favourite integration approval."},
                headers=origin_headers,
            )
            assert approval.status_code == 200, approval.text

            # Create a draft product.
            created = seller_client.post(
                f"{base}/products",
                json={
                    "name": "Favourite Integration Test Product",
                    "description": "Product used for favourites persistence testing.",
                    "price": "25.00",
                    "currency": "CNY",
                    "available_quantity": 12,
                    "availability_status": "in_stock",
                },
                headers=origin_headers,
            )
            assert created.status_code == 201, created.text
            product_id = created.json()["product"]["product_id"]

            # An active listing needs at least one image.
            image_buffer = BytesIO()
            Image.new("RGB", (32, 32), (40, 130, 90)).save(
                image_buffer,
                format="JPEG",
            )
            uploaded = seller_client.post(
                f"{base}/products/{product_id}/images",
                data={"alt_text": "Favourite integration product"},
                files={
                    "file": (
                        "favourite-product.jpg",
                        image_buffer.getvalue(),
                        "image/jpeg",
                    )
                },
                headers=origin_headers,
            )
            assert uploaded.status_code == 201, uploaded.text

            published = seller_client.post(
                f"{base}/products/{product_id}/publish",
                headers=origin_headers,
            )
            assert published.status_code == 200, published.text

            # Both buyers start with independent empty favourite lists.
            initial_a = buyer_a_client.get(f"{base}/favorites")
            initial_b = buyer_b_client.get(f"{base}/favorites")
            assert initial_a.status_code == 200, initial_a.text
            assert initial_b.status_code == 200, initial_b.text
            assert initial_a.json()["favorites"] == []
            assert initial_b.json()["favorites"] == []

            favorite_url = f"{base}/favorites/{product_id}"

            # Buyer A saves the product. Repeating the request is harmless.
            saved_a = buyer_a_client.post(
                favorite_url,
                headers=origin_headers,
            )
            assert saved_a.status_code == 200, saved_a.text
            assert saved_a.json() == {"favorited": True}

            duplicate_a = buyer_a_client.post(
                favorite_url,
                headers=origin_headers,
            )
            assert duplicate_a.status_code == 200, duplicate_a.text

            # Buyer B cannot remove Buyer A's favourite.
            other_buyer_delete = buyer_b_client.delete(
                favorite_url,
                headers=origin_headers,
            )
            assert other_buyer_delete.status_code == 200

            after_other_delete = buyer_a_client.get(f"{base}/favorites")
            assert after_other_delete.status_code == 200
            assert [
                item["product_id"]
                for item in after_other_delete.json()["favorites"]
            ] == [product_id]

            assert buyer_b_client.get(
                f"{base}/favorites"
            ).json()["favorites"] == []

            # Buyer B can independently save the same product.
            saved_b = buyer_b_client.post(
                favorite_url,
                headers=origin_headers,
            )
            assert saved_b.status_code == 200, saved_b.text

            # The database contains one row per buyer, not one global row.
            persisted = (
                db.table("nowv_marketplace_favorites")
                .select("user_id,product_id")
                .eq("product_id", product_id)
                .execute()
                .data
            )
            assert isinstance(persisted, list)
            assert {
                (row["user_id"], row["product_id"])
                for row in persisted
            } == {
                (buyer_a_id, product_id),
                (buyer_b_id, product_id),
            }

            # Both lists return the full shared product representation.
            for buyer_client in (buyer_a_client, buyer_b_client):
                listing = buyer_client.get(f"{base}/favorites")
                assert listing.status_code == 200, listing.text
                favorites = listing.json()["favorites"]
                assert len(favorites) == 1
                assert favorites[0]["product_id"] == product_id
                assert favorites[0]["name"] == (
                    "Favourite Integration Test Product"
                )
                assert favorites[0]["currency"] == "CNY"
                assert len(favorites[0]["images"]) == 1
                assert favorites[0]["seller"]["shop_name"] == (
                    "Favourite Integration Shop"
                )

            # Removing Buyer A's favourite leaves Buyer B's saved row intact.
            removed_a = buyer_a_client.delete(
                favorite_url,
                headers=origin_headers,
            )
            assert removed_a.status_code == 200, removed_a.text
            assert removed_a.json() == {"favorited": False}

            # Repeated removal is also idempotent.
            removed_a_again = buyer_a_client.delete(
                favorite_url,
                headers=origin_headers,
            )
            assert removed_a_again.status_code == 200

            final_a = buyer_a_client.get(f"{base}/favorites")
            final_b = buyer_b_client.get(f"{base}/favorites")
            assert final_a.status_code == 200
            assert final_b.status_code == 200
            assert final_a.json()["favorites"] == []
            assert [
                item["product_id"]
                for item in final_b.json()["favorites"]
            ] == [product_id]

            final_rows = (
                db.table("nowv_marketplace_favorites")
                .select("user_id,product_id")
                .eq("product_id", product_id)
                .execute()
                .data
            )
            assert final_rows == [{
                "user_id": buyer_b_id,
                "product_id": product_id,
            }]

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
                "Marketplace favourites integration cleanup failed: "
                + cleanup.stderr
            )

def test_marketplace_cart_persists_and_isolated_between_buyers(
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

    seller, buyer_a, buyer_b = [
        "mpcart_" + secrets.token_hex(7)
        for _ in range(3)
    ]
    usernames = [seller, buyer_a, buyer_b]
    quoted_usernames = ", ".join(
        f"'{username}'" for username in usernames
    )
    password = "NowV-Local-Marketplace-2026!"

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
        str(tmp_path / "private-cart-test-images"),
    )
    _create_product_image_storage.cache_clear()
    db = create_supabase_client(settings)

    try:
        with (
            TestClient(app, client=("127.0.0.1", 12481)) as registrar,
            TestClient(app, client=("127.0.0.1", 12482)) as seller_client,
            TestClient(app, client=("127.0.0.1", 12483)) as buyer_a_client,
            TestClient(app, client=("127.0.0.1", 12484)) as buyer_b_client,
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

            user_ids = {
                row["username"]: row["nowv_id"]
                for row in rows
            }
            seller_id = user_ids[seller]
            buyer_a_id = user_ids[buyer_a]
            buyer_b_id = user_ids[buyer_b]

            monkeypatch.setattr(
                settings,
                "marketplace_reviewer_ids",
                buyer_a_id,
            )

            _login(seller_client, seller, password)
            _login(buyer_a_client, buyer_a, password)
            _login(buyer_b_client, buyer_b, password)

            base = "/api/v1/marketplace"
            headers = {"Origin": _trusted_origin()}

            application = seller_client.post(
                f"{base}/seller-application",
                json=_application_payload("Cart Integration Shop"),
                headers=headers,
            )
            assert application.status_code == 201, application.text

            approval = buyer_a_client.post(
                f"{base}/review/applications/{seller_id}/approve",
                json={"reviewer_notes": "Cart integration approval."},
                headers=headers,
            )
            assert approval.status_code == 200, approval.text

            created = seller_client.post(
                f"{base}/products",
                json={
                    "name": "Cart Integration Test Product",
                    "description": "Product used for cart persistence testing.",
                    "price": "50.00",
                    "currency": "CNY",
                    "available_quantity": 5,
                    "availability_status": "in_stock",
                },
                headers=headers,
            )
            assert created.status_code == 201, created.text
            product_id = created.json()["product"]["product_id"]

            image_buffer = BytesIO()
            Image.new("RGB", (32, 32), (40, 130, 90)).save(
                image_buffer,
                format="JPEG",
            )
            uploaded = seller_client.post(
                f"{base}/products/{product_id}/images",
                data={"alt_text": "Cart integration product"},
                files={
                    "file": (
                        "cart-product.jpg",
                        image_buffer.getvalue(),
                        "image/jpeg",
                    )
                },
                headers=headers,
            )
            assert uploaded.status_code == 201, uploaded.text

            published = seller_client.post(
                f"{base}/products/{product_id}/publish",
                headers=headers,
            )
            assert published.status_code == 200, published.text

            # Both buyers begin without a cart.
            initial_a = buyer_a_client.get(f"{base}/cart")
            initial_b = buyer_b_client.get(f"{base}/cart")
            assert initial_a.status_code == 200, initial_a.text
            assert initial_b.status_code == 200, initial_b.text
            assert initial_a.json()["cart"] is None
            assert initial_b.json()["cart"] is None

            item_url = f"{base}/cart/items/{product_id}"

            # PUT sets an absolute quantity; repeating it must not increment.
            added_a = buyer_a_client.put(
                item_url,
                json={"quantity": 2},
                headers=headers,
            )
            assert added_a.status_code == 200, added_a.text

            repeated_a = buyer_a_client.put(
                item_url,
                json={"quantity": 2},
                headers=headers,
            )
            assert repeated_a.status_code == 200, repeated_a.text

            cart_a = buyer_a_client.get(f"{base}/cart").json()["cart"]
            assert cart_a is not None
            assert len(cart_a["items"]) == 1
            assert cart_a["items"][0]["product_id"] == product_id
            assert cart_a["items"][0]["quantity"] == 2

            # Re-adding a listed line must wait for the cart lock first.
            _assert_marketplace_cart_add_locks_cart_before_product(
                psql=psql,
                db_url=db_url,
                cart_id=cart_a["cart_id"],
                product_id=product_id,
                add_sql=(
                    "SELECT public.nowv_set_marketplace_cart_item("
                    f"'{buyer_a_id}', '{product_id}'::UUID, 2);"
                ),
            )

            # Setting a new quantity replaces the previous quantity.
            updated_a = buyer_a_client.put(
                item_url,
                json={"quantity": 4},
                headers=headers,
            )
            assert updated_a.status_code == 200, updated_a.text

            cart_a = buyer_a_client.get(f"{base}/cart").json()["cart"]
            assert cart_a["items"][0]["quantity"] == 4

            # Quantity beyond current stock is rejected without changing the cart.
            excessive = buyer_a_client.put(
                item_url,
                json={"quantity": 6},
                headers=headers,
            )
            assert excessive.status_code == 409, excessive.text

            unchanged_a = buyer_a_client.get(f"{base}/cart").json()["cart"]
            assert unchanged_a["items"][0]["quantity"] == 4

            # Buyer B has a separate cart for the same product.
            still_empty_b = buyer_b_client.get(f"{base}/cart")
            assert still_empty_b.status_code == 200
            assert still_empty_b.json()["cart"] is None

            added_b = buyer_b_client.put(
                item_url,
                json={"quantity": 1},
                headers=headers,
            )
            assert added_b.status_code == 200, added_b.text

            cart_a = buyer_a_client.get(f"{base}/cart").json()["cart"]
            cart_b = buyer_b_client.get(f"{base}/cart").json()["cart"]
            assert cart_a["cart_id"] != cart_b["cart_id"]
            assert cart_a["items"][0]["quantity"] == 4
            assert cart_b["items"][0]["quantity"] == 1

            persisted_carts = (
                db.table("nowv_carts")
                .select("cart_id,buyer_id,status")
                .in_("buyer_id", [buyer_a_id, buyer_b_id])
                .eq("status", "active")
                .execute()
                .data
            )
            assert isinstance(persisted_carts, list)
            assert {
                row["buyer_id"] for row in persisted_carts
            } == {buyer_a_id, buyer_b_id}
            assert len(persisted_carts) == 2

            persisted_items = (
                db.table("nowv_cart_items")
                .select("cart_id,product_id,quantity")
                .eq("product_id", product_id)
                .execute()
                .data
            )
            assert isinstance(persisted_items, list)
            assert len(persisted_items) == 2
            assert {
                (row["cart_id"], row["quantity"])
                for row in persisted_items
            } == {
                (cart_a["cart_id"], 4),
                (cart_b["cart_id"], 1),
            }

            # Remove by exact cart-line ID; Buyer B remains unaffected.
            buyer_a_line_id = cart_a["items"][0]["cart_item_id"]
            removed_a = buyer_a_client.delete(
                f"{base}/cart/items/{buyer_a_line_id}",
                headers=headers,
            )
            assert removed_a.status_code == 200, removed_a.text
            assert removed_a.json()["cart"]["items"] == []

            unaffected_b = buyer_b_client.get(f"{base}/cart")
            assert unaffected_b.status_code == 200
            assert unaffected_b.json()["cart"]["items"][0]["quantity"] == 1

            # Re-add and clear Buyer A's cart; Buyer B remains untouched.
            readded_a = buyer_a_client.put(
                item_url,
                json={"quantity": 3},
                headers=headers,
            )
            assert readded_a.status_code == 200, readded_a.text

            cleared_a = buyer_a_client.delete(
                f"{base}/cart",
                headers=headers,
            )
            assert cleared_a.status_code == 200, cleared_a.text
            assert cleared_a.json()["cart"]["items"] == []

            final_a = buyer_a_client.get(f"{base}/cart").json()["cart"]
            final_b = buyer_b_client.get(f"{base}/cart").json()["cart"]
            assert final_a is not None
            assert final_a["items"] == []
            assert final_b["items"][0]["product_id"] == product_id
            assert final_b["items"][0]["quantity"] == 1

            final_rows = (
                db.table("nowv_cart_items")
                .select("cart_id,product_id,quantity")
                .eq("product_id", product_id)
                .execute()
                .data
            )
            assert final_rows == [{
                "cart_id": final_b["cart_id"],
                "product_id": product_id,
                "quantity": 1,
            }]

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
                "Marketplace cart integration cleanup failed: "
                + cleanup.stderr
            )

def test_marketplace_offer_lifecycle_and_negotiated_cart(
    monkeypatch,
    tmp_path,
):
    from datetime import datetime
    from uuid import uuid4
    from decimal import Decimal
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

    seller, buyer_a, buyer_b = [
        "mpoffer_" + secrets.token_hex(7)
        for _ in range(3)
    ]
    usernames = [seller, buyer_a, buyer_b]
    quoted_usernames = ", ".join(
        f"'{username}'" for username in usernames
    )
    user_id_query = (
        "SELECT nowv_id FROM public.nowv_users "
        f"WHERE username IN ({quoted_usernames})"
    )

    # Remove dependent records first. Conversation deletion cascades through
    # negotiation, offers and their special chat messages.
    cleanup_sql = (
        "DELETE FROM public.nowv_marketplace_order_items "
        "WHERE order_id IN ("
        "SELECT order_id FROM public.nowv_marketplace_orders "
        "WHERE confirmation_id IN ("
        "SELECT confirmation_id "
        "FROM public.nowv_marketplace_order_confirmations "
        f"WHERE buyer_id IN ({user_id_query})));\n"
        "DELETE FROM public.nowv_marketplace_orders "
        "WHERE confirmation_id IN ("
        "SELECT confirmation_id "
        "FROM public.nowv_marketplace_order_confirmations "
        f"WHERE buyer_id IN ({user_id_query}));\n"
        "DELETE FROM public.nowv_marketplace_order_confirmations "
        f"WHERE buyer_id IN ({user_id_query});\n"
        "DELETE FROM public.nowv_cart_items "
        "WHERE cart_id IN ("
        "SELECT cart_id FROM public.nowv_carts "
        f"WHERE buyer_id IN ({user_id_query}));\n"
        "DELETE FROM public.nowv_carts "
        f"WHERE buyer_id IN ({user_id_query});\n"
        "DELETE FROM public.nowv_conversations "
        "WHERE conversation_id IN ("
        "SELECT conversation_id "
        "FROM public.nowv_conversation_participants "
        f"WHERE user_id IN ({user_id_query}));\n"
        "DELETE FROM public.nowv_marketplace_products "
        f"WHERE seller_id IN ({user_id_query});\n"
        "DELETE FROM public.nowv_marketplace_seller_applications "
        f"WHERE user_id IN ({user_id_query}) "
        f"OR reviewed_by IN ({user_id_query});\n"
        "DELETE FROM public.nowv_user_sessions "
        f"WHERE user_id IN ({user_id_query});\n"
        "DELETE FROM public.nowv_users "
        f"WHERE username IN ({quoted_usernames});\n"
    )

    original_reviewer_ids = settings.marketplace_reviewer_ids
    monkeypatch.setenv(
        "NOWV_PRODUCT_IMAGE_DIR",
        str(tmp_path / "private-marketplace-offer-images"),
    )
    _create_product_image_storage.cache_clear()
    db = create_supabase_client(settings)

    try:
        with (
            TestClient(app, client=("127.0.0.1", 12581)) as registrar,
            TestClient(app, client=("127.0.0.1", 12582)) as seller_client,
            TestClient(app, client=("127.0.0.1", 12583)) as buyer_a_client,
            TestClient(app, client=("127.0.0.1", 12584)) as buyer_b_client,
        ):
            password = "NowV-Local-Marketplace-2026!"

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

            user_ids = {
                row["username"]: row["nowv_id"]
                for row in rows
            }
            seller_id = user_ids[seller]
            buyer_a_id = user_ids[buyer_a]
            buyer_b_id = user_ids[buyer_b]

            monkeypatch.setattr(
                settings,
                "marketplace_reviewer_ids",
                buyer_a_id,
            )

            _login(seller_client, seller, password)
            _login(buyer_a_client, buyer_a, password)
            _login(buyer_b_client, buyer_b, password)

            base = "/api/v1/marketplace"
            headers = {"Origin": _trusted_origin()}

            application = seller_client.post(
                f"{base}/seller-application",
                json=_application_payload("Offer Integration Shop"),
                headers=headers,
            )
            assert application.status_code == 201, application.text

            approval = buyer_a_client.post(
                f"{base}/review/applications/{seller_id}/approve",
                json={"reviewer_notes": "Offer integration approval."},
                headers=headers,
            )
            assert approval.status_code == 200, approval.text

            created = seller_client.post(
                f"{base}/products",
                json={
                    "name": "Offer Integration Test Product",
                    "description": "Product used for offer lifecycle testing.",
                    "price": "50.00",
                    "currency": "CNY",
                    "available_quantity": 5,
                    "availability_status": "in_stock",
                },
                headers=headers,
            )
            assert created.status_code == 201, created.text
            product_id = created.json()["product"]["product_id"]

            image_buffer = BytesIO()
            Image.new("RGB", (32, 32), (40, 130, 90)).save(
                image_buffer,
                format="JPEG",
            )
            uploaded = seller_client.post(
                f"{base}/products/{product_id}/images",
                data={"alt_text": "Offer integration product"},
                files={
                    "file": (
                        "offer-product.jpg",
                        image_buffer.getvalue(),
                        "image/jpeg",
                    )
                },
                headers=headers,
            )
            assert uploaded.status_code == 201, uploaded.text

            published = seller_client.post(
                f"{base}/products/{product_id}/publish",
                headers=headers,
            )
            assert published.status_code == 200, published.text

            conversation_response = buyer_a_client.post(
                "/api/v1/messaging/conversations",
                json={"other_user_id": seller_id},
                headers=headers,
            )
            assert conversation_response.status_code == 201, (
                conversation_response.text
            )
            conversation_id = conversation_response.json()[
                "conversation"
            ]["conversation_id"]

            # Buyer A creates the first structured offer.
            first_response = buyer_a_client.post(
                f"{base}/offers",
                json={
                    "conversation_id": conversation_id,
                    "product_id": product_id,
                    "quantity": 2,
                    "unit_price": "45.00",
                    "currency": "CNY",
                    "note": "Initial buyer offer.",
                },
                headers=headers,
            )
            assert first_response.status_code == 201, first_response.text
            first = first_response.json()
            assert first["result"] == "created"

            negotiation_id = first["negotiation"]["negotiation_id"]
            first_offer = first["offer"]
            first_offer_id = first_offer["offer_id"]

            assert first_offer["status"] == "pending"
            assert first_offer["sender_id"] == buyer_a_id
            assert first_offer["recipient_id"] == seller_id
            assert first_offer["quantity"] == 2
            assert first_offer["currency"] == "CNY"

            created_at = datetime.fromisoformat(
                first_offer["created_at"].replace("Z", "+00:00")
            )
            expires_at = datetime.fromisoformat(
                first_offer["expires_at"].replace("Z", "+00:00")
            )
            expiry_seconds = (expires_at - created_at).total_seconds()
            assert 47 * 3600 <= expiry_seconds <= 48 * 3600 + 5

            # Seller counters. The first offer remains an immutable record.
            counter_response = seller_client.post(
                f"{base}/offers/{first_offer_id}/respond",
                json={
                    "action": "counter",
                    "quantity": 3,
                    "unit_price": "42.50",
                    "currency": "CNY",
                    "note": "Seller counteroffer.",
                },
                headers=headers,
            )
            assert counter_response.status_code == 200, (
                counter_response.text
            )
            counter_result = counter_response.json()
            assert counter_result["result"] == "countered"

            previous_offer = counter_result["previous_offer"]
            counter_offer = counter_result["offer"]
            counter_offer_id = counter_offer["offer_id"]

            assert previous_offer["offer_id"] == first_offer_id
            assert previous_offer["status"] == "countered"
            assert counter_offer["parent_offer_id"] == first_offer_id
            assert counter_offer["status"] == "pending"
            assert counter_offer["sender_id"] == seller_id
            assert counter_offer["recipient_id"] == buyer_a_id
            assert counter_offer["quantity"] == 3
            assert Decimal(str(counter_offer["unit_price"])) == Decimal("42.5")
            assert counter_offer["currency"] == "CNY"

            # Only the recipient, Buyer A, can accept the counteroffer.
            accepted_response = buyer_a_client.post(
                f"{base}/offers/{counter_offer_id}/respond",
                json={"action": "accept"},
                headers=headers,
            )
            assert accepted_response.status_code == 200, (
                accepted_response.text
            )
            accepted_result = accepted_response.json()
            assert accepted_result["result"] == "accepted"
            assert accepted_result["offer"]["offer_id"] == counter_offer_id
            assert accepted_result["offer"]["status"] == "accepted"
            assert accepted_result["negotiation"]["status"] == "agreed"

            # Negotiation history is available to both participants.
            buyer_history = buyer_a_client.get(
                f"{base}/negotiations/{negotiation_id}"
            )
            seller_history = seller_client.get(
                f"{base}/negotiations/{negotiation_id}"
            )
            assert buyer_history.status_code == 200, buyer_history.text
            assert seller_history.status_code == 200, seller_history.text

            buyer_history_json = buyer_history.json()
            assert buyer_history_json["negotiation"]["status"] == "agreed", buyer_history.text
            assert [
                item["offer_id"] for item in buyer_history_json["offers"]
            ] == [first_offer_id, counter_offer_id]
            assert [
                item["status"] for item in buyer_history_json["offers"]
            ] == ["countered", "accepted"]

            # The structured offers are ordinary timeline messages with
            # explicit offer IDs, not edits to free-form chat messages.
            buyer_messages = buyer_a_client.get(
                f"/api/v1/messaging/conversations/{conversation_id}/messages"
            )
            seller_messages = seller_client.get(
                f"/api/v1/messaging/conversations/{conversation_id}/messages"
            )
            assert buyer_messages.status_code == 200, buyer_messages.text
            assert seller_messages.status_code == 200, seller_messages.text

            for response in (buyer_messages, seller_messages):
                offer_messages = [
                    message
                    for message in response.json()["messages"]
                    if message.get("message_type") == "marketplace_offer"
                ]
                assert len(offer_messages) == 2
                assert {
                    message.get("marketplace_offer_id")
                    for message in offer_messages
                } == {first_offer_id, counter_offer_id}

            persisted_offers = (
                db.table("nowv_marketplace_offers")
                .select(
                    "offer_id,parent_offer_id,status,sender_id,recipient_id,"
                    "quantity,unit_price,currency"
                )
                .eq("negotiation_id", negotiation_id)
                .order("offer_number")
                .execute()
                .data
            )
            assert isinstance(persisted_offers, list)
            assert len(persisted_offers) == 2
            assert persisted_offers[0]["offer_id"] == first_offer_id
            assert persisted_offers[0]["status"] == "countered"
            assert persisted_offers[1]["offer_id"] == counter_offer_id
            assert persisted_offers[1]["parent_offer_id"] == first_offer_id
            assert persisted_offers[1]["status"] == "accepted"
            assert Decimal(str(persisted_offers[1]["unit_price"])) == Decimal("42.50")
            assert persisted_offers[1]["currency"] == "CNY"

            persisted_messages = (
                db.table("nowv_messages")
                .select("message_id,marketplace_offer_id,message_type")
                .eq("conversation_id", conversation_id)
                .eq("message_type", "marketplace_offer")
                .execute()
                .data
            )
            assert isinstance(persisted_messages, list)
            assert len(persisted_messages) == 2
            assert {
                message["marketplace_offer_id"]
                for message in persisted_messages
            } == {first_offer_id, counter_offer_id}

            # Buyer A adds the accepted offer, not the original countered
            # offer, to the existing cart using negotiated pricing.
            add_response = buyer_a_client.post(
                f"{base}/offers/{counter_offer_id}/add-to-cart",
                headers=headers,
            )
            assert add_response.status_code == 200, add_response.text
            cart = add_response.json()["cart"]
            assert cart is not None
            assert len(cart["items"]) == 1

            cart_item = cart["items"][0]
            assert cart_item["product_id"] == product_id
            assert cart_item["quantity"] == 3
            assert cart_item["pricing_mode"] == "negotiated"
            assert cart_item["marketplace_offer_id"] == counter_offer_id
            assert Decimal(str(cart_item["offer"]["unit_price"])) == Decimal("42.5")
            assert cart_item["offer"]["currency"] == "CNY"
            assert cart_item["offer"]["offer_id"] == counter_offer_id
            assert cart_item["offer"]["status"] == "accepted"

            # Re-adding an accepted offer must wait for the cart lock first.
            _assert_marketplace_cart_add_locks_cart_before_product(
                psql=psql,
                db_url=db_url,
                cart_id=cart["cart_id"],
                product_id=product_id,
                add_sql=(
                    "SELECT public.nowv_add_accepted_marketplace_offer_to_cart("
                    f"'{buyer_a_id}', '{counter_offer_id}'::UUID);"
                ),
            )

            # A listed-price line can coexist with an accepted negotiated
            # line for the same product. It must not overwrite that deal.
            listed_update = buyer_a_client.put(
                f"{base}/cart/items/{product_id}",
                json={"quantity": 1},
                headers=headers,
            )
            assert listed_update.status_code == 200, listed_update.text

            unchanged_cart = buyer_a_client.get(f"{base}/cart")
            assert unchanged_cart.status_code == 200, unchanged_cart.text
            unchanged_items = unchanged_cart.json()["cart"]["items"]
            first_deal_line = next(
                item for item in unchanged_items
                if item["marketplace_offer_id"] == counter_offer_id
            )
            listed_line = next(
                item for item in unchanged_items
                if item["pricing_mode"] == "listed"
            )
            assert first_deal_line["quantity"] == 3
            assert first_deal_line["pricing_mode"] == "negotiated"
            assert listed_line["product_id"] == product_id
            assert listed_line["quantity"] == 1

            # Exact-line updates change only the selected listed line.
            exact_listed_update = buyer_a_client.put(
                f"{base}/cart/lines/{listed_line['cart_item_id']}",
                json={"quantity": 2},
                headers=headers,
            )
            assert exact_listed_update.status_code == 200, (
                exact_listed_update.text
            )
            exact_items = exact_listed_update.json()["cart"]["items"]
            exact_listed_line = next(
                item for item in exact_items
                if item["cart_item_id"] == listed_line["cart_item_id"]
            )
            exact_deal_line = next(
                item for item in exact_items
                if item["cart_item_id"] == cart_item["cart_item_id"]
            )
            assert exact_listed_line["quantity"] == 2
            assert exact_deal_line["quantity"] == 3
            assert exact_deal_line["pricing_mode"] == "negotiated"

            # Accepted negotiated terms cannot be edited through the cart.
            denied_deal_update = buyer_a_client.put(
                f"{base}/cart/lines/{cart_item['cart_item_id']}",
                json={"quantity": 4},
                headers=headers,
            )
            assert denied_deal_update.status_code == 409, (
                denied_deal_update.text
            )
            after_denied_update = buyer_a_client.get(f"{base}/cart")
            assert after_denied_update.status_code == 200
            after_denied_items = after_denied_update.json()["cart"]["items"]
            unchanged_deal_line = next(
                item for item in after_denied_items
                if item["cart_item_id"] == cart_item["cart_item_id"]
            )
            assert unchanged_deal_line["quantity"] == 3

            # Acceptance closes round one. A fresh offer for the same
            # product must create an independent second negotiation.
            second_response = buyer_a_client.post(
                f"{base}/offers",
                json={
                    "conversation_id": conversation_id,
                    "product_id": product_id,
                    "quantity": 1,
                    "unit_price": "40.00",
                    "currency": "CNY",
                    "note": "A separate purchase negotiation.",
                },
                headers=headers,
            )
            assert second_response.status_code == 201, second_response.text
            second_result = second_response.json()
            second_negotiation_id = second_result["negotiation"]["negotiation_id"]
            second_offer_id = second_result["offer"]["offer_id"]

            assert second_negotiation_id != negotiation_id
            assert second_result["offer"]["status"] == "pending"

            second_round_row = (
                db.table("nowv_marketplace_negotiations")
                .select("round_number,status")
                .eq("negotiation_id", second_negotiation_id)
                .single()
                .execute()
                .data
            )
            assert second_round_row["round_number"] == 2
            assert second_round_row["status"] == "open"

            second_acceptance = seller_client.post(
                f"{base}/offers/{second_offer_id}/respond",
                json={"action": "accept"},
                headers=headers,
            )
            assert second_acceptance.status_code == 200, second_acceptance.text
            assert second_acceptance.json()["result"] == "accepted"
            assert second_acceptance.json()["negotiation"]["status"] == "agreed"

            second_add = buyer_a_client.post(
                f"{base}/offers/{second_offer_id}/add-to-cart",
                headers=headers,
            )
            assert second_add.status_code == 200, second_add.text
            second_cart_items = second_add.json()["cart"]["items"]

            negotiated_lines = [
                item for item in second_cart_items
                if item["pricing_mode"] == "negotiated"
            ]
            assert len(negotiated_lines) == 2
            assert {
                item["marketplace_offer_id"] for item in negotiated_lines
            } == {counter_offer_id, second_offer_id}
            assert len({
                item["cart_item_id"] for item in negotiated_lines
            }) == 2

            # Re-adding the same accepted offer is idempotent.
            repeated_add = buyer_a_client.post(
                f"{base}/offers/{second_offer_id}/add-to-cart",
                headers=headers,
            )
            assert repeated_add.status_code == 200, repeated_add.text
            repeated_items = repeated_add.json()["cart"]["items"]
            assert len([
                item for item in repeated_items
                if item["pricing_mode"] == "negotiated"
            ]) == 2

            # The second accepted round also closes. A third offer starts
            # round three instead of reopening either previous round.
            third_response = buyer_a_client.post(
                f"{base}/offers",
                json={
                    "conversation_id": conversation_id,
                    "product_id": product_id,
                    "quantity": 1,
                    "unit_price": "39.00",
                    "currency": "CNY",
                    "note": "A third independent negotiation.",
                },
                headers=headers,
            )
            assert third_response.status_code == 201, third_response.text
            third_negotiation_id = third_response.json()["negotiation"]["negotiation_id"]
            assert third_negotiation_id not in {
                negotiation_id,
                second_negotiation_id,
            }

            third_round_row = (
                db.table("nowv_marketplace_negotiations")
                .select("round_number,status")
                .eq("negotiation_id", third_negotiation_id)
                .single()
                .execute()
                .data
            )
            assert third_round_row["round_number"] == 3
            assert third_round_row["status"] == "open"
            # Buyer B cannot inspect this negotiation or add its accepted
            # offer to a different account's cart.
            denied_history = buyer_b_client.get(
                f"{base}/offers/{counter_offer_id}/negotiation"
            )
            assert denied_history.status_code == 404, denied_history.text

            denied_add = buyer_b_client.post(
                f"{base}/offers/{counter_offer_id}/add-to-cart",
                headers=headers,
            )
            assert denied_add.status_code == 404, denied_add.text

            buyer_b_cart = buyer_b_client.get(f"{base}/cart")
            assert buyer_b_cart.status_code == 200, buyer_b_cart.text
            assert buyer_b_cart.json()["cart"] is None

            # Confirm the negotiated cart line is persisted against the
            # accepted offer and belongs only to Buyer A.
            persisted_cart_rows = (
                db.table("nowv_cart_items")
                .select(
                    "cart_id,product_id,quantity,pricing_mode,"
                    "marketplace_offer_id"
                )
                .eq("marketplace_offer_id", counter_offer_id)
                .execute()
                .data
            )
            assert isinstance(persisted_cart_rows, list)
            assert len(persisted_cart_rows) == 1
            persisted_line = persisted_cart_rows[0]
            assert persisted_line["product_id"] == product_id
            assert persisted_line["quantity"] == 3
            assert persisted_line["pricing_mode"] == "negotiated"
            assert persisted_line["marketplace_offer_id"] == counter_offer_id

            owner_cart = (
                db.table("nowv_carts")
                .select("cart_id,buyer_id")
                .eq("cart_id", persisted_line["cart_id"])
                .single()
                .execute()
                .data
            )
            assert owner_cart["buyer_id"] == buyer_a_id
            assert owner_cart["buyer_id"] != buyer_b_id

            # Removing the first accepted deal removes only its own cart
            # line. The second deal and listed line for the same product stay.
            remove_first = buyer_a_client.delete(
                f"{base}/cart/items/{cart_item['cart_item_id']}",
                headers=headers,
            )
            assert remove_first.status_code == 200, remove_first.text
            remaining_items = remove_first.json()["cart"]["items"]

            assert all(
                item["cart_item_id"] != cart_item["cart_item_id"]
                for item in remaining_items
            )
            assert any(
                item["marketplace_offer_id"] == second_offer_id
                for item in remaining_items
            )
            assert any(
                item["pricing_mode"] == "listed"
                and item["product_id"] == product_id
                for item in remaining_items
            )
            assert len([
                item for item in remaining_items
                if item["pricing_mode"] == "negotiated"
            ]) == 1

            # Confirm the complete cart atomically. Listed and negotiated
            # pricing remain distinct historical order items.
            active_cart = (
                db.table("nowv_carts")
                .select("cart_id,status")
                .eq("buyer_id", buyer_a_id)
                .eq("status", "active")
                .single()
                .execute()
                .data
            )
            assert active_cart["status"] == "active"

            confirmation_key = str(uuid4())
            confirmation_response = buyer_a_client.post(
                f"{base}/cart/confirm",
                json={"idempotency_key": confirmation_key},
                headers=headers,
            )
            assert confirmation_response.status_code == 200, (
                confirmation_response.text
            )

            confirmation = confirmation_response.json()["confirmation"]
            confirmation_id = confirmation["confirmation_id"]

            assert confirmation["idempotency_key"] == confirmation_key
            assert len(confirmation["orders"]) == 1

            order = confirmation["orders"][0]
            assert order["buyer_id"] == buyer_a_id
            assert order["seller_id"] == seller_id
            assert order["currency"] == "CNY"
            assert order["status"] == "confirmed"
            assert Decimal(str(order["subtotal"])) == Decimal("140.00")
            assert order["item_count"] == 2
            assert len(order["items"]) == 2

            listed_order_item = next(
                item for item in order["items"]
                if item["pricing_mode"] == "listed"
            )
            negotiated_order_item = next(
                item for item in order["items"]
                if item["pricing_mode"] == "negotiated"
            )

            assert listed_order_item["product_id"] == product_id
            assert listed_order_item["quantity"] == 2
            assert Decimal(str(listed_order_item["unit_price"])) == (
                Decimal("50.00")
            )
            assert Decimal(str(listed_order_item["line_total"])) == (
                Decimal("100.00")
            )
            assert listed_order_item["marketplace_offer_id"] is None
            assert listed_order_item["offer_snapshot"] is None

            assert negotiated_order_item["product_id"] == product_id
            assert negotiated_order_item["quantity"] == 1
            assert negotiated_order_item["marketplace_offer_id"] == (
                second_offer_id
            )
            assert Decimal(str(negotiated_order_item["unit_price"])) == (
                Decimal("40.00")
            )
            assert Decimal(str(negotiated_order_item["line_total"])) == (
                Decimal("40.00")
            )
            assert negotiated_order_item["offer_snapshot"] is not None

            # Successful confirmation converts the cart but retains lines.
            converted_cart = (
                db.table("nowv_carts")
                .select("cart_id,status")
                .eq("cart_id", active_cart["cart_id"])
                .single()
                .execute()
                .data
            )
            assert converted_cart["status"] == "converted"

            retained_cart_lines = (
                db.table("nowv_cart_items")
                .select("cart_item_id")
                .eq("cart_id", active_cart["cart_id"])
                .execute()
                .data
            )
            assert len(retained_cart_lines) == 2

            # Verify the confirmation and order records in the database.
            persisted_confirmation = (
                db.table("nowv_marketplace_order_confirmations")
                .select("confirmation_id,buyer_id,idempotency_key")
                .eq("confirmation_id", confirmation_id)
                .single()
                .execute()
                .data
            )
            assert persisted_confirmation["buyer_id"] == buyer_a_id
            assert persisted_confirmation["idempotency_key"] == (
                confirmation_key
            )

            persisted_orders = (
                db.table("nowv_marketplace_orders")
                .select("order_id,confirmation_id,seller_id,currency,subtotal")
                .eq("confirmation_id", confirmation_id)
                .execute()
                .data
            )
            assert len(persisted_orders) == 1
            assert persisted_orders[0]["order_id"] == order["order_id"]

            persisted_items = (
                db.table("nowv_marketplace_order_items")
                .select(
                    "cart_item_id,product_id,marketplace_offer_id,"
                    "pricing_mode,quantity,unit_price,line_total"
                )
                .eq("order_id", order["order_id"])
                .execute()
                .data
            )
            assert len(persisted_items) == 2
            assert {
                item["pricing_mode"] for item in persisted_items
            } == {"listed", "negotiated"}

            # The same key must return the original confirmation without
            # creating duplicate confirmation, order, or item rows.
            retry_response = buyer_a_client.post(
                f"{base}/cart/confirm",
                json={"idempotency_key": confirmation_key},
                headers=headers,
            )
            assert retry_response.status_code == 200, retry_response.text

            retry_confirmation = retry_response.json()["confirmation"]
            assert retry_confirmation["confirmation_id"] == confirmation_id
            assert retry_confirmation["idempotency_key"] == confirmation_key
            assert retry_confirmation["orders"] == confirmation["orders"]

            assert len(
                db.table("nowv_marketplace_order_confirmations")
                .select("confirmation_id")
                .eq("buyer_id", buyer_a_id)
                .eq("idempotency_key", confirmation_key)
                .execute()
                .data
            ) == 1
            assert len(
                db.table("nowv_marketplace_orders")
                .select("order_id")
                .eq("confirmation_id", confirmation_id)
                .execute()
                .data
            ) == 1
            assert len(
                db.table("nowv_marketplace_order_items")
                .select("order_item_id")
                .eq("order_id", order["order_id"])
                .execute()
                .data
            ) == 2

            # Buyer B cannot confirm Buyer A's converted cart.
            buyer_b_confirmation = buyer_b_client.post(
                f"{base}/cart/confirm",
                json={"idempotency_key": str(uuid4())},
                headers=headers,
            )
            assert buyer_b_confirmation.status_code == 409, (
                buyer_b_confirmation.text
            )

            buyer_b_cart_after = buyer_b_client.get(f"{base}/cart")
            assert buyer_b_cart_after.status_code == 200
            assert buyer_b_cart_after.json()["cart"] is None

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
                "Marketplace offer integration cleanup failed: "
                + cleanup.stderr
            )

def test_marketplace_checkout_groups_sellers_currencies_and_rolls_back(
    monkeypatch,
    tmp_path,
):
    from decimal import Decimal
    from io import BytesIO
    from uuid import uuid4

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

    seller_a, seller_b, buyer = [
        "mpgroup_" + secrets.token_hex(7)
        for _ in range(3)
    ]
    usernames = [seller_a, seller_b, buyer]
    quoted_usernames = ", ".join(
        f"'{username}'" for username in usernames
    )
    user_id_query = (
        "SELECT nowv_id FROM public.nowv_users "
        f"WHERE username IN ({quoted_usernames})"
    )

    cleanup_sql = (
        "DELETE FROM public.nowv_marketplace_order_items "
        "WHERE order_id IN ("
        "SELECT order_id FROM public.nowv_marketplace_orders "
        "WHERE confirmation_id IN ("
        "SELECT confirmation_id "
        "FROM public.nowv_marketplace_order_confirmations "
        f"WHERE buyer_id IN ({user_id_query})));\n"
        "DELETE FROM public.nowv_marketplace_orders "
        "WHERE confirmation_id IN ("
        "SELECT confirmation_id "
        "FROM public.nowv_marketplace_order_confirmations "
        f"WHERE buyer_id IN ({user_id_query}));\n"
        "DELETE FROM public.nowv_marketplace_order_confirmations "
        f"WHERE buyer_id IN ({user_id_query});\n"
        "DELETE FROM public.nowv_cart_items "
        "WHERE cart_id IN ("
        "SELECT cart_id FROM public.nowv_carts "
        f"WHERE buyer_id IN ({user_id_query}));\n"
        "DELETE FROM public.nowv_carts "
        f"WHERE buyer_id IN ({user_id_query});\n"
        "DELETE FROM public.nowv_marketplace_products "
        f"WHERE seller_id IN ({user_id_query});\n"
        "DELETE FROM public.nowv_marketplace_seller_applications "
        f"WHERE user_id IN ({user_id_query}) "
        f"OR reviewed_by IN ({user_id_query});\n"
        "DELETE FROM public.nowv_user_sessions "
        f"WHERE user_id IN ({user_id_query});\n"
        "DELETE FROM public.nowv_users "
        f"WHERE username IN ({quoted_usernames});\n"
    )

    original_reviewer_ids = settings.marketplace_reviewer_ids
    monkeypatch.setenv(
        "NOWV_PRODUCT_IMAGE_DIR",
        str(tmp_path / "private-marketplace-group-images"),
    )
    _create_product_image_storage.cache_clear()
    db = create_supabase_client(settings)

    try:
        with (
            TestClient(app, client=("127.0.0.1", 12601)) as registrar,
            TestClient(app, client=("127.0.0.1", 12602)) as seller_a_client,
            TestClient(app, client=("127.0.0.1", 12603)) as seller_b_client,
            TestClient(app, client=("127.0.0.1", 12604)) as buyer_client,
        ):
            password = "NowV-Local-Marketplace-2026!"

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

            user_ids = {
                row["username"]: row["nowv_id"]
                for row in rows
            }
            seller_a_id = user_ids[seller_a]
            seller_b_id = user_ids[seller_b]
            buyer_id = user_ids[buyer]

            monkeypatch.setattr(
                settings,
                "marketplace_reviewer_ids",
                buyer_id,
            )

            _login(seller_a_client, seller_a, password)
            _login(seller_b_client, seller_b, password)
            _login(buyer_client, buyer, password)

            base = "/api/v1/marketplace"
            headers = {"Origin": _trusted_origin()}

            for seller_client, seller_id, shop_name, username in (
                (
                    seller_a_client,
                    seller_a_id,
                    "Grouping Integration Shop A",
                    seller_a,
                ),
                (
                    seller_b_client,
                    seller_b_id,
                    "Grouping Integration Shop B",
                    seller_b,
                ),
            ):
                application_payload = _application_payload(shop_name)
                application_payload["contact_email"] = (
                    username + "@example.com"
                )
                application = seller_client.post(
                    f"{base}/seller-application",
                    json=application_payload,
                    headers=headers,
                )
                assert application.status_code == 201, application.text

                approval = buyer_client.post(
                    f"{base}/review/applications/{seller_id}/approve",
                    json={"reviewer_notes": "Checkout grouping test."},
                    headers=headers,
                )
                assert approval.status_code == 200, approval.text

            image_buffer = BytesIO()
            Image.new("RGB", (32, 32), (40, 130, 90)).save(
                image_buffer,
                format="JPEG",
            )
            image_bytes = image_buffer.getvalue()

            def create_published_product(
                seller_client,
                *,
                name,
                price,
                currency,
            ):
                created = seller_client.post(
                    f"{base}/products",
                    json={
                        "name": name,
                        "description": (
                            "Product used for order grouping integration tests."
                        ),
                        "price": price,
                        "currency": currency,
                        "available_quantity": 100,
                        "availability_status": "in_stock",
                    },
                    headers=headers,
                )
                assert created.status_code == 201, created.text
                product_id = created.json()["product"]["product_id"]

                uploaded = seller_client.post(
                    f"{base}/products/{product_id}/images",
                    data={"alt_text": name},
                    files={
                        "file": (
                            "grouping-product.jpg",
                            image_bytes,
                            "image/jpeg",
                        )
                    },
                    headers=headers,
                )
                assert uploaded.status_code == 201, uploaded.text

                published = seller_client.post(
                    f"{base}/products/{product_id}/publish",
                    headers=headers,
                )
                assert published.status_code == 200, published.text
                return product_id

            # Seller A contributes two CNY listings and one NGN listing.
            # Seller B contributes another CNY listing.
            products = {
                "a_cny_one": create_published_product(
                    seller_a_client,
                    name="Grouping Seller A CNY Product One",
                    price="10.00",
                    currency="CNY",
                ),
                "a_cny_two": create_published_product(
                    seller_a_client,
                    name="Grouping Seller A CNY Product Two",
                    price="15.00",
                    currency="CNY",
                ),
                "a_ngn": create_published_product(
                    seller_a_client,
                    name="Grouping Seller A NGN Product",
                    price="2000.00",
                    currency="NGN",
                ),
                "b_cny": create_published_product(
                    seller_b_client,
                    name="Grouping Seller B CNY Product",
                    price="30.00",
                    currency="CNY",
                ),
            }

            cart_quantities = {
                "a_cny_one": 2,
                "a_cny_two": 1,
                "a_ngn": 2,
                "b_cny": 3,
            }

            for product_key, quantity in cart_quantities.items():
                added = buyer_client.put(
                    f"{base}/cart/items/{products[product_key]}",
                    json={"quantity": quantity},
                    headers=headers,
                )
                assert added.status_code == 200, added.text

            active_cart = (
                db.table("nowv_carts")
                .select("cart_id,status")
                .eq("buyer_id", buyer_id)
                .eq("status", "active")
                .single()
                .execute()
                .data
            )
            assert active_cart["status"] == "active"

            cart_items = (
                db.table("nowv_cart_items")
                .select("cart_item_id,product_id,quantity")
                .eq("cart_id", active_cart["cart_id"])
                .execute()
                .data
            )
            assert len(cart_items) == 4
            cart_item_ids = [
                item["cart_item_id"] for item in cart_items
            ]

            # Make the last seller in database sort order ineligible.
            # Earlier seller groups can be inserted first, so this also
            # exercises rollback of work already performed in the function.
            ordered_sellers = (
                db.table("nowv_users")
                .select("nowv_id")
                .in_("nowv_id", [seller_a_id, seller_b_id])
                .order("nowv_id")
                .execute()
                .data
            )
            assert len(ordered_sellers) == 2
            failing_seller_id = ordered_sellers[-1]["nowv_id"]

            original_seller_review = (
                db.table("nowv_marketplace_seller_applications")
                .select("reviewer_notes,reviewed_by,reviewed_at")
                .eq("user_id", failing_seller_id)
                .single()
                .execute()
                .data
            )

            changed = (
                db.table("nowv_marketplace_seller_applications")
                .update({
                    "status": "pending",
                    "reviewer_notes": None,
                    "reviewed_by": None,
                    "reviewed_at": None,
                })
                .eq("user_id", failing_seller_id)
                .execute()
            )
            assert changed is not None

            failed_confirmation_key = str(uuid4())
            failed_confirmation = buyer_client.post(
                f"{base}/cart/confirm",
                json={"idempotency_key": failed_confirmation_key},
                headers=headers,
            )
            assert failed_confirmation.status_code == 409, (
                failed_confirmation.text
            )

            # The failed transaction must leave no historical order rows
            # and must not consume the buyer's idempotency key.
            assert (
                db.table("nowv_marketplace_order_confirmations")
                .select("confirmation_id")
                .eq("buyer_id", buyer_id)
                .eq("idempotency_key", failed_confirmation_key)
                .execute()
                .data
                == []
            )
            assert (
                db.table("nowv_marketplace_orders")
                .select("order_id")
                .eq("buyer_id", buyer_id)
                .execute()
                .data
                == []
            )
            assert (
                db.table("nowv_marketplace_order_items")
                .select("order_item_id")
                .in_("cart_item_id", cart_item_ids)
                .execute()
                .data
                == []
            )

            cart_after_failure = (
                db.table("nowv_carts")
                .select("cart_id,status")
                .eq("cart_id", active_cart["cart_id"])
                .single()
                .execute()
                .data
            )
            assert cart_after_failure["status"] == "active"

            retained_after_failure = (
                db.table("nowv_cart_items")
                .select("cart_item_id,product_id,quantity")
                .eq("cart_id", active_cart["cart_id"])
                .execute()
                .data
            )
            assert len(retained_after_failure) == 4
            assert {
                item["cart_item_id"] for item in retained_after_failure
            } == set(cart_item_ids)

            # Restore seller eligibility and retry with the same key.
            restored = (
                db.table("nowv_marketplace_seller_applications")
                .update({
                    "status": "approved",
                    **original_seller_review,
                })
                .eq("user_id", failing_seller_id)
                .execute()
            )
            assert restored is not None

            successful_response = buyer_client.post(
                f"{base}/cart/confirm",
                json={"idempotency_key": failed_confirmation_key},
                headers=headers,
            )
            assert successful_response.status_code == 200, (
                successful_response.text
            )

            confirmation = successful_response.json()["confirmation"]
            assert confirmation["idempotency_key"] == failed_confirmation_key
            assert len(confirmation["orders"]) == 3

            expected_groups = {
                (seller_a_id, "CNY"): {
                    "subtotal": Decimal("35.00"),
                    "items": {
                        products["a_cny_one"]: (
                            2, Decimal("10.00"), Decimal("20.00")
                        ),
                        products["a_cny_two"]: (
                            1, Decimal("15.00"), Decimal("15.00")
                        ),
                    },
                },
                (seller_a_id, "NGN"): {
                    "subtotal": Decimal("4000.00"),
                    "items": {
                        products["a_ngn"]: (
                            2, Decimal("2000.00"), Decimal("4000.00")
                        ),
                    },
                },
                (seller_b_id, "CNY"): {
                    "subtotal": Decimal("90.00"),
                    "items": {
                        products["b_cny"]: (
                            3, Decimal("30.00"), Decimal("90.00")
                        ),
                    },
                },
            }

            orders_by_group = {
                (order["seller_id"], order["currency"]): order
                for order in confirmation["orders"]
            }
            assert set(orders_by_group) == set(expected_groups)

            for group_key, expected in expected_groups.items():
                order = orders_by_group[group_key]
                assert order["buyer_id"] == buyer_id
                assert order["status"] == "confirmed"
                assert Decimal(str(order["subtotal"])) == (
                    expected["subtotal"]
                )
                assert order["item_count"] == len(expected["items"])
                assert len(order["items"]) == len(expected["items"])

                actual_items = {
                    item["product_id"]: item
                    for item in order["items"]
                }
                assert set(actual_items) == set(expected["items"])

                for product_id, (
                    quantity,
                    unit_price,
                    line_total,
                ) in expected["items"].items():
                    item = actual_items[product_id]
                    assert item["quantity"] == quantity
                    assert item["pricing_mode"] == "listed"
                    assert item["marketplace_offer_id"] is None
                    assert Decimal(str(item["unit_price"])) == unit_price
                    assert Decimal(str(item["line_total"])) == line_total

            # One confirmation, three orders, and four separate order items.
            confirmation_id = confirmation["confirmation_id"]
            assert len(
                db.table("nowv_marketplace_order_confirmations")
                .select("confirmation_id")
                .eq("buyer_id", buyer_id)
                .eq("idempotency_key", failed_confirmation_key)
                .execute()
                .data
            ) == 1
            persisted_orders = (
                db.table("nowv_marketplace_orders")
                .select("order_id,seller_id,currency")
                .eq("confirmation_id", confirmation_id)
                .execute()
                .data
            )
            assert len(persisted_orders) == 3

            order_ids = [row["order_id"] for row in persisted_orders]
            persisted_items = (
                db.table("nowv_marketplace_order_items")
                .select("order_item_id,cart_item_id,product_id")
                .in_("order_id", order_ids)
                .execute()
                .data
            )
            assert len(persisted_items) == 4
            assert {
                item["cart_item_id"] for item in persisted_items
            } == set(cart_item_ids)

            converted_cart = (
                db.table("nowv_carts")
                .select("status")
                .eq("cart_id", active_cart["cart_id"])
                .single()
                .execute()
                .data
            )
            assert converted_cart["status"] == "converted"

            # Checkout must wait while another transaction holds the
            # active cart row lock.
            added_for_lock_test = buyer_client.put(
                f"{base}/cart/items/{products['a_cny_one']}",
                json={"quantity": 1},
                headers=headers,
            )
            assert added_for_lock_test.status_code == 200, (
                added_for_lock_test.text
            )

            lock_test_cart = (
                db.table("nowv_carts")
                .select("cart_id")
                .eq("buyer_id", buyer_id)
                .eq("status", "active")
                .single()
                .execute()
                .data
            )
            lock_test_cart_id = lock_test_cart["cart_id"]
            concurrent_key = str(uuid4())

            from time import monotonic, sleep

            application_name = "nowv_checkout_lock_test"
            locker_sql = (
                f"SET application_name = '{application_name}'; "
                "BEGIN; "
                "SELECT cart_id FROM public.nowv_carts "
                f"WHERE cart_id = '{lock_test_cart_id}' FOR UPDATE; "
                "SELECT pg_sleep(3); "
                "COMMIT;"
            )
            locker = subprocess.Popen(
                [
                    psql, "-d", db_url, "-X", "-qAt",
                    "-v", "ON_ERROR_STOP=1", "-c", locker_sql,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
            checkout = None
            try:
                # Wait until PostgreSQL confirms the lock-holder is inside
                # pg_sleep. At that point its transaction still holds the
                # active cart row lock.
                lock_held = False
                deadline = monotonic() + 10
                activity_sql = (
                    "SELECT EXISTS ("
                    "SELECT 1 FROM pg_stat_activity "
                    f"WHERE application_name = '{application_name}' "
                    "AND state = 'active' AND wait_event = 'PgSleep'"
                    ");"
                )

                while monotonic() < deadline:
                    if locker.poll() is not None:
                        _, locker_stderr = locker.communicate()
                        raise AssertionError(
                            "Lock-holder exited before acquiring the lock: "
                            f"{locker_stderr}"
                        )

                    activity = subprocess.run(
                        [
                            psql, "-d", db_url, "-X", "-qAt",
                            "-v", "ON_ERROR_STOP=1", "-c", activity_sql,
                        ],
                        capture_output=True,
                        text=True,
                        timeout=5,
                    )
                    assert activity.returncode == 0, activity.stderr
                    if activity.stdout.strip() == "t":
                        lock_held = True
                        break
                    sleep(0.05)

                assert lock_held, (
                    "PostgreSQL never confirmed the cart lock-holder "
                    "entered pg_sleep."
                )

                checkout_sql = (
                    "SELECT public.nowv_confirm_marketplace_cart("
                    f"'{buyer_id}', '{concurrent_key}'::UUID);"
                )
                checkout = subprocess.Popen(
                    [
                        psql, "-d", db_url, "-X", "-qAt",
                        "-v", "ON_ERROR_STOP=1", "-c", checkout_sql,
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )

                sleep(0.4)
                assert checkout.poll() is None, (
                    "Checkout finished before the cart row lock was released."
                )

                checkout_stdout, checkout_stderr = checkout.communicate(
                    timeout=20
                )
                assert checkout.returncode == 0, checkout_stderr
                assert checkout_stdout.strip(), (
                    "Checkout returned no confirmation result."
                )

                _, locker_stderr = locker.communicate(timeout=10)
                assert locker.returncode == 0, locker_stderr
            finally:
                if locker.poll() is None:
                    locker.terminate()
                    locker.communicate(timeout=10)
                if checkout is not None and checkout.poll() is None:
                    checkout.communicate(timeout=20)

            persisted_lock_confirmation = (
                db.table("nowv_marketplace_order_confirmations")
                .select("confirmation_id,idempotency_key")
                .eq("buyer_id", buyer_id)
                .eq("idempotency_key", concurrent_key)
                .single()
                .execute()
                .data
            )
            assert (
                persisted_lock_confirmation["idempotency_key"]
                == concurrent_key
            )

            converted_lock_cart = (
                db.table("nowv_carts")
                .select("status")
                .eq("cart_id", lock_test_cart_id)
                .single()
                .execute()
                .data
            )
            assert converted_lock_cart["status"] == "converted"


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
                "Marketplace checkout grouping cleanup failed: "
                + cleanup.stderr
            )
