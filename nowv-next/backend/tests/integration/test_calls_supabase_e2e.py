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


_tokens: dict[str, str] = {}
_token_lock = Lock()


@pytest.fixture(autouse=True)
def capture_verification_email():
    class CapturingDelivery:
        def send_verification_email(self, *, recipient, token):
            with _token_lock:
                _tokens[recipient.lower()] = token

    def verification_service():
        repository = SupabaseAuthRepository(create_supabase_client(settings))
        return EmailVerificationService(repository, CapturingDelivery())

    _tokens.clear()
    app.dependency_overrides[get_email_verification_service] = (
        verification_service
    )
    yield
    app.dependency_overrides.pop(get_email_verification_service, None)
    _tokens.clear()


@pytest.fixture(autouse=True)
def relax_auth_rate_limits(monkeypatch):
    monkeypatch.setattr(
        RateLimitService,
        "LIMITS",
        {
            "auth_login": (1000, 60),
            "auth_register": (1000, 3600),
            "auth_verify_email": (1000, 3600),
        },
    )


def _origin() -> str:
    return "http://localhost:3000"


def _register(client, username: str, password: str) -> None:
    email = username + "@example.com"
    response = client.post(
        "/api/v1/auth/register",
        json={
            "username": username,
            "email": email,
            "display_name": "Audio Call Integration Tester",
            "preferred_lang": "English",
            "password": password,
        },
        headers={"Origin": _origin()},
    )
    assert response.status_code == 201, response.text

    with _token_lock:
        token = _tokens.get(email.lower())
    assert token, f"No verification token captured for {email}."

    verified = client.post(
        "/api/v1/auth/verify-email",
        json={"token": token},
        headers={"Origin": _origin()},
    )
    assert verified.status_code == 200, verified.text


def _login(client, username: str, password: str) -> None:
    response = client.post(
        "/api/v1/auth/login",
        json={"identifier": username, "password": password},
        headers={"Origin": _origin()},
    )
    assert response.status_code == 200, response.text


def test_audio_call_round_trip_and_signal_privacy():
    assert settings.environment == "test"
    assert settings.supabase_configured
    assert urlsplit(settings.supabase_url).hostname in {"127.0.0.1", "localhost"}
    assert _origin() in settings.trusted_origins

    db_url = os.environ["NOWV_TEST_DATABASE_URL"]
    psql = os.environ["NOWV_TEST_PSQL_BIN"]
    assert urlsplit(db_url).hostname in {"127.0.0.1", "localhost"}

    usernames = ["callit_" + secrets.token_hex(6) for _ in range(3)]
    user_a, user_b, user_c = usernames
    password = "NowV-Local-Calls-2026!"

    quoted = ", ".join(f"'{username}'" for username in usernames)
    cleanup_sql = (
        "DELETE FROM public.nowv_user_sessions "
        "WHERE user_id IN (SELECT nowv_id FROM public.nowv_users "
        f"WHERE username IN ({quoted}));\n"
        "DELETE FROM public.nowv_users "
        f"WHERE username IN ({quoted});\n"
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
                _register(registrar, username, password)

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

            conversation_response = client_a.post(
                "/api/v1/messaging/conversations",
                json={"other_user_id": id_b},
                headers={"Origin": _origin()},
            )
            assert conversation_response.status_code == 201, (
                conversation_response.text
            )
            conversation_id = conversation_response.json()["conversation"][
                "conversation_id"
            ]

            # A conversation member cannot invite a user outside that conversation.
            outsider_call = client_a.post(
                "/api/v1/calls",
                json={
                    "conversation_id": conversation_id,
                    "callee_id": id_c,
                },
                headers={"Origin": _origin()},
            )
            assert outsider_call.status_code == 403, outsider_call.text

            # Caller A creates the invitation for B.
            created = client_a.post(
                "/api/v1/calls",
                json={
                    "conversation_id": conversation_id,
                    "callee_id": id_b,
                },
                headers={"Origin": _origin()},
            )
            assert created.status_code == 201, created.text
            call = created.json()["call"]
            call_id = call["call_id"]
            assert call["status"] == "ringing"
            assert call["caller_id"] == id_a
            assert call["callee_id"] == id_b

            # Both participants can retrieve the call; C cannot.
            assert client_a.get(f"/api/v1/calls/{call_id}").status_code == 200
            assert client_b.get(f"/api/v1/calls/{call_id}").status_code == 200
            assert client_c.get(f"/api/v1/calls/{call_id}").status_code == 403

            # Only the invited user may accept.
            wrong_accept = client_a.post(
                f"/api/v1/calls/{call_id}/accept",
                headers={"Origin": _origin()},
            )
            assert wrong_accept.status_code == 403, wrong_accept.text

            outsider_accept = client_c.post(
                f"/api/v1/calls/{call_id}/accept",
                headers={"Origin": _origin()},
            )
            assert outsider_accept.status_code == 403, outsider_accept.text


            # A sends its WebRTC offer. Only B may retrieve that signal.
            offer = {
                "type": "offer",
                "sdp": "v=0\r\no=nowv 1 1 IN IP4 127.0.0.1\r\ns=NowV\r\nt=0 0\r\n",
            }
            sent_offer = client_a.post(
                f"/api/v1/calls/{call_id}/signals",
                json={"signal_type": "offer", "payload": offer},
                headers={"Origin": _origin()},
            )
            assert sent_offer.status_code == 201, sent_offer.text
            offer_id = sent_offer.json()["signal_id"]

            signals_b = client_b.get(f"/api/v1/calls/{call_id}/signals")
            assert signals_b.status_code == 200, signals_b.text
            assert len(signals_b.json()["signals"]) == 1
            received_offer = signals_b.json()["signals"][0]
            assert received_offer["signal_id"] == offer_id
            assert received_offer["signal_type"] == "offer"
            assert received_offer["payload"] == offer
            assert received_offer["sender_id"] == id_a

            signals_a = client_a.get(f"/api/v1/calls/{call_id}/signals")
            assert signals_a.status_code == 200, signals_a.text
            assert signals_a.json()["signals"] == []

            signals_c = client_c.get(f"/api/v1/calls/{call_id}/signals")
            assert signals_c.status_code == 403, signals_c.text

            # B accepts after receiving A's offer.
            accepted = client_b.post(
                f"/api/v1/calls/{call_id}/accept",
                headers={"Origin": _origin()},
            )
            assert accepted.status_code == 200, accepted.text
            assert accepted.json()["result"]["status"] == "accepted"

            # B sends its answer; only A may retrieve it.
            answer = {
                "type": "answer",
                "sdp": "v=0\r\no=nowv 2 2 IN IP4 127.0.0.1\r\ns=NowV\r\nt=0 0\r\n",
            }
            sent_answer = client_b.post(
                f"/api/v1/calls/{call_id}/signals",
                json={"signal_type": "answer", "payload": answer},
                headers={"Origin": _origin()},
            )
            assert sent_answer.status_code == 201, sent_answer.text
            answer_id = sent_answer.json()["signal_id"]

            signals_a = client_a.get(f"/api/v1/calls/{call_id}/signals")
            assert signals_a.status_code == 200, signals_a.text
            received_answer = signals_a.json()["signals"]
            assert len(received_answer) == 1
            assert received_answer[0]["signal_id"] == answer_id
            assert received_answer[0]["signal_type"] == "answer"
            assert received_answer[0]["payload"] == answer
            assert received_answer[0]["sender_id"] == id_b

            # Cursor-based polling does not replay already delivered signals.
            after_offer = client_b.get(
                f"/api/v1/calls/{call_id}/signals",
                params={"after_signal_id": offer_id},
            )
            assert after_offer.status_code == 200, after_offer.text
            assert after_offer.json()["signals"] == []

            # Either participant can end an accepted call.
            ended = client_b.post(
                f"/api/v1/calls/{call_id}/end",
                headers={"Origin": _origin()},
            )
            assert ended.status_code == 200, ended.text
            assert ended.json()["result"]["status"] == "ended"

            final_call = client_a.get(f"/api/v1/calls/{call_id}")
            assert final_call.status_code == 200, final_call.text
            assert final_call.json()["call"]["status"] == "ended"

            # Ended calls cannot accept new signalling.
            late_signal = client_a.post(
                f"/api/v1/calls/{call_id}/signals",
                json={
                    "signal_type": "ice_candidate",
                    "payload": {"candidate": "candidate:late"},
                },
                headers={"Origin": _origin()},
            )
            assert late_signal.status_code == 409, late_signal.text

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
                "Could not clean up temporary audio call test accounts: "
                + cleanup.stderr
            )
