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
            "display_name": "Calling Integration Tester",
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


def test_call_lifecycle_authorization_and_livekit_configuration(monkeypatch):
    # This test covers calls without LiveKit; isolate it from local .env credentials.
    monkeypatch.setattr(settings, "livekit_url", None)
    monkeypatch.setattr(settings, "livekit_api_key", None)
    monkeypatch.setattr(settings, "livekit_api_secret", None)
    assert settings.environment == "test"
    assert settings.supabase_configured
    assert not settings.livekit_configured, (
        "This local integration test expects LiveKit credentials to remain "
        "unconfigured; test real LiveKit token issuance separately."
    )

    api_host = urlsplit(settings.supabase_url).hostname
    db_url = os.environ["NOWV_TEST_DATABASE_URL"]
    db_host = urlsplit(db_url).hostname
    psql = os.environ["NOWV_TEST_PSQL_BIN"]

    assert api_host in {"127.0.0.1", "localhost"}
    assert db_host in {"127.0.0.1", "localhost"}
    assert _trusted_origin() in settings.trusted_origins

    usernames = ["callit_" + secrets.token_hex(6) for _ in range(3)]
    user_a, user_b, user_c = usernames
    password = "NowV-Local-Calling-2026!"

    quoted_usernames = ", ".join(f"'{username}'" for username in usernames)
    cleanup_sql = (
        "DELETE FROM public.nowv_user_sessions "
        "WHERE user_id IN ("
        "SELECT nowv_id FROM public.nowv_users "
        f"WHERE username IN ({quoted_usernames}));\n"
        "DELETE FROM public.nowv_users "
        f"WHERE username IN ({quoted_usernames});\n"
    )

    db = create_supabase_client(settings)

    try:
        with (
            TestClient(app, client=("127.0.0.1", 12451)) as registrar,
            TestClient(app, client=("127.0.0.1", 12452)) as client_a,
            TestClient(app, client=("127.0.0.1", 12453)) as client_b,
            TestClient(app, client=("127.0.0.1", 12454)) as client_c,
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
            id_a, id_b, id_c = (
                user_ids[user_a],
                user_ids[user_b],
                user_ids[user_c],
            )

            _login(client_a, user_a, password)
            _login(client_b, user_b, password)
            _login(client_c, user_c, password)

            origin = {"Origin": _trusted_origin()}

            # Create a real direct conversation between caller and recipient.
            conversation_response = client_a.post(
                "/api/v1/messaging/conversations",
                json={"other_user_id": id_b},
                headers=origin,
            )
            assert conversation_response.status_code == 201, (
                conversation_response.text
            )
            conversation_id = conversation_response.json()["conversation"][
                "conversation_id"
            ]

            # The caller creates a voice call; identity comes from the session.
            created = client_a.post(
                "/api/v1/calls",
                json={
                    "conversation_id": conversation_id,
                    "call_type": "voice",
                },
                headers=origin,
            )
            assert created.status_code == 201, created.text
            call = created.json()["call"]
            call_id = call["call_id"]
            assert call["caller_id"] == id_a
            assert call["recipient_id"] == id_b
            assert call["status"] == "ringing"

            # The recipient sees the invitation; the caller does not.
            incoming_b = client_b.get("/api/v1/calls/incoming")
            assert incoming_b.status_code == 200, incoming_b.text
            assert [item["call_id"] for item in incoming_b.json()["calls"]] == [
                call_id
            ]

            incoming_a = client_a.get("/api/v1/calls/incoming")
            assert incoming_a.status_code == 200, incoming_a.text
            assert incoming_a.json()["calls"] == []

            # A third account cannot retrieve this call.
            forbidden_get = client_c.get(f"/api/v1/calls/{call_id}")
            assert forbidden_get.status_code == 404

            # Only the recipient can accept or reject.
            forbidden_accept = client_a.post(
                f"/api/v1/calls/{call_id}/accept",
                headers=origin,
            )
            assert forbidden_accept.status_code == 404

            # A second active call in the same conversation is rejected.
            duplicate = client_a.post(
                "/api/v1/calls",
                json={
                    "conversation_id": conversation_id,
                    "call_type": "video",
                },
                headers=origin,
            )
            assert duplicate.status_code == 409, duplicate.text

            accepted = client_b.post(
                f"/api/v1/calls/{call_id}/accept",
                headers=origin,
            )
            assert accepted.status_code == 200, accepted.text
            assert accepted.json()["call"]["status"] == "accepted"

            # Repeated acceptance is idempotent.
            accepted_again = client_b.post(
                f"/api/v1/calls/{call_id}/accept",
                headers=origin,
            )
            assert accepted_again.status_code == 200, accepted_again.text
            assert accepted_again.json()["call"]["status"] == "accepted"

            # No LiveKit credentials: lifecycle works, media token does not.
            token_response = client_a.post(
                f"/api/v1/calls/{call_id}/token",
                headers=origin,
            )
            assert token_response.status_code == 503, token_response.text

            # Either participant can end an accepted call.
            ended = client_a.post(
                f"/api/v1/calls/{call_id}/end",
                headers=origin,
            )
            assert ended.status_code == 200, ended.text
            assert ended.json()["call"]["status"] == "ended"

            # Both participants can retrieve the terminal call record.
            caller_view = client_a.get(f"/api/v1/calls/{call_id}")
            recipient_view = client_b.get(f"/api/v1/calls/{call_id}")
            assert caller_view.status_code == 200
            assert recipient_view.status_code == 200
            assert caller_view.json()["call"]["status"] == "ended"

            # A new call can be created after the previous call terminates.
            cancelled_call = client_a.post(
                "/api/v1/calls",
                json={
                    "conversation_id": conversation_id,
                    "call_type": "video",
                },
                headers=origin,
            )
            assert cancelled_call.status_code == 201, cancelled_call.text
            cancelled_id = cancelled_call.json()["call"]["call_id"]

            # Only the caller can cancel a ringing call.
            forbidden_cancel = client_b.post(
                f"/api/v1/calls/{cancelled_id}/cancel",
                headers=origin,
            )
            assert forbidden_cancel.status_code == 404

            cancelled = client_a.post(
                f"/api/v1/calls/{cancelled_id}/cancel",
                headers=origin,
            )
            assert cancelled.status_code == 200, cancelled.text
            assert cancelled.json()["call"]["status"] == "cancelled"

            # Recipient can reject a separate ringing invitation.
            rejected_call = client_a.post(
                "/api/v1/calls",
                json={
                    "conversation_id": conversation_id,
                    "call_type": "voice",
                },
                headers=origin,
            )
            assert rejected_call.status_code == 201, rejected_call.text
            rejected_id = rejected_call.json()["call"]["call_id"]

            rejected = client_b.post(
                f"/api/v1/calls/{rejected_id}/reject",
                headers=origin,
            )
            assert rejected.status_code == 200, rejected.text
            assert rejected.json()["call"]["status"] == "rejected"

            # A terminal invitation cannot subsequently be accepted.
            cannot_accept = client_b.post(
                f"/api/v1/calls/{rejected_id}/accept",
                headers=origin,
            )
            assert cannot_accept.status_code == 409

    finally:
        cleanup = subprocess.run(
            [
                psql,
                "-d", db_url,
                "-X",
                "-v", "ON_ERROR_STOP=1",
                "-c", cleanup_sql,
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if cleanup.returncode != 0:
            pytest.fail(
                "Could not clean up temporary calling test accounts: "
                + cleanup.stderr
            )
