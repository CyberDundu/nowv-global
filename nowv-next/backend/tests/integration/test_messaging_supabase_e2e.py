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
from supabase import create_client

from app.api.dependencies import (
    get_email_verification_service,
    get_messaging_service,
)
from app.core.config import settings
from app.core.supabase import create_supabase_client
from app.main import app
from app.repositories.supabase_auth import SupabaseAuthRepository
from app.repositories.supabase_messaging import SupabaseMessagingRepository
from app.repositories.messaging_errors import RepositoryRecordNotFoundError
from app.services.email_verification import EmailVerificationService
from app.services.voice_storage import PrivateVoiceStorage
from app.services.attachment_storage import SupabaseAttachmentStorage
from app.services.messaging import MessagingService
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
            "display_name": "Messaging Integration Tester",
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


def test_private_messaging_round_trip_and_membership_enforcement(tmp_path):
    assert settings.environment == "test"
    assert settings.supabase_configured

    api_host = urlsplit(settings.supabase_url).hostname
    db_url = os.environ["NOWV_TEST_DATABASE_URL"]
    db_host = urlsplit(db_url).hostname
    psql = os.environ["NOWV_TEST_PSQL_BIN"]

    assert api_host in {"127.0.0.1", "localhost"}
    assert db_host in {"127.0.0.1", "localhost"}
    assert _trusted_origin() in settings.trusted_origins

    # These names contain only a fixed prefix and random lowercase hex.
    usernames = [
        "msgit_" + secrets.token_hex(6)
        for _ in range(3)
    ]
    user_a, user_b, user_c = usernames
    password = "NowV-Local-Messaging-2026!"

    db = create_supabase_client(settings)

    quoted_usernames = ", ".join(f"'{username}'" for username in usernames)
    cleanup_sql = (
        "DELETE FROM public.nowv_user_sessions "
        "WHERE user_id IN ("
        "SELECT nowv_id FROM public.nowv_users "
        f"WHERE username IN ({quoted_usernames}));\n"
        "DELETE FROM public.nowv_users "
        f"WHERE username IN ({quoted_usernames});\n"
    )

    try:
        with (
            TestClient(app, client=("127.0.0.1", 12345)) as registrar,
            TestClient(app, client=("127.0.0.1", 12346)) as client_a,
            TestClient(app, client=("127.0.0.1", 12347)) as client_b,
            TestClient(app, client=("127.0.0.1", 12348)) as client_c,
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
            id_a = user_ids[user_a]
            id_b = user_ids[user_b]
            id_c = user_ids[user_c]

            _login(client_a, user_a, password)
            _login(client_b, user_b, password)
            _login(client_c, user_c, password)

            # Username search returns the other accounts, never the caller.
            search = client_a.get(
                "/api/v1/messaging/users",
                params={"query": "msgit_"},
            )
            assert search.status_code == 200, search.text
            search_ids = {
                user["nowv_id"] for user in search.json()["users"]
            }
            assert id_a not in search_ids
            assert {id_b, id_c}.issubset(search_ids)
            assert all(
                "email" not in user
                for user in search.json()["users"]
            )

            # Creating the same direct conversation twice returns one ID.
            created = client_a.post(
                "/api/v1/messaging/conversations",
                json={"other_user_id": id_b},
                headers={"Origin": _trusted_origin()},
            )
            assert created.status_code == 201, created.text
            conversation = created.json()["conversation"]
            conversation_id = conversation["conversation_id"]
            assert conversation["created"] is True

            repeated = client_a.post(
                "/api/v1/messaging/conversations",
                json={"other_user_id": id_b},
                headers={"Origin": _trusted_origin()},
            )
            assert repeated.status_code == 201, repeated.text
            assert (
                repeated.json()["conversation"]["conversation_id"]
                == conversation_id
            )
            assert repeated.json()["conversation"]["created"] is False

            # The recipient sees the same conversation and the correct peer.
            inbox_b = client_b.get("/api/v1/messaging/conversations")
            assert inbox_b.status_code == 200, inbox_b.text
            conversations_b = inbox_b.json()["conversations"]
            assert len(conversations_b) == 1
            assert conversations_b[0]["conversation_id"] == conversation_id
            assert conversations_b[0]["other_user"]["nowv_id"] == id_a

            # Establish the global incoming-message baseline before sending.
            baseline_a = client_a.get(
                "/api/v1/messaging/incoming-messages"
            )
            assert baseline_a.status_code == 200, baseline_a.text
            assert baseline_a.json()["messages"] == []
            baseline_time_a = baseline_a.json()["server_time"]

            # Both users can send messages; sender IDs come from sessions.
            sent_a = client_a.post(
                f"/api/v1/messaging/conversations/{conversation_id}/messages",
                json={"body": "Hello from user A"},
                headers={"Origin": _trusted_origin()},
            )
            assert sent_a.status_code == 201, sent_a.text
            assert sent_a.json()["message"]["sender_id"] == id_a

            # Presence is recorded for the authenticated session user.
            presence_a = client_a.post(
                "/api/v1/messaging/presence",
                headers={"Origin": _trusted_origin()},
            )
            assert presence_a.status_code == 204, presence_a.text

            # The recipient sees the incoming message as unread and A online.
            inbox_b = client_b.get("/api/v1/messaging/conversations")
            assert inbox_b.status_code == 200, inbox_b.text
            conversation_b = next(
                item for item in inbox_b.json()["conversations"]
                if item["conversation_id"] == conversation_id
            )
            assert conversation_b["unread_count"] == 1
            assert conversation_b["other_user"]["is_online"] is True

            # Reading the conversation clears the recipient's unread count.
            marked_read_b = client_b.post(
                f"/api/v1/messaging/conversations/{conversation_id}/read",
                headers={"Origin": _trusted_origin()},
            )
            assert marked_read_b.status_code == 204, marked_read_b.text

            inbox_b_after_read = client_b.get(
                "/api/v1/messaging/conversations"
            )
            assert inbox_b_after_read.status_code == 200
            conversation_b_after_read = next(
                item for item in inbox_b_after_read.json()["conversations"]
                if item["conversation_id"] == conversation_id
            )
            assert conversation_b_after_read["unread_count"] == 0

            sent_b = client_b.post(
                f"/api/v1/messaging/conversations/{conversation_id}/messages",
                json={"body": "Hello back from user B"},
                headers={"Origin": _trusted_origin()},
            )
            assert sent_b.status_code == 201, sent_b.text
            assert sent_b.json()["message"]["sender_id"] == id_b

            # A second conversation proves the global feed spans conversations.
            created_ac = client_c.post(
                "/api/v1/messaging/conversations",
                json={"other_user_id": id_a},
                headers={"Origin": _trusted_origin()},
            )
            assert created_ac.status_code == 201, created_ac.text
            conversation_ac_id = created_ac.json()["conversation"][
                "conversation_id"
            ]

            sent_c = client_c.post(
                f"/api/v1/messaging/conversations/{conversation_ac_id}/messages",
                json={"body": "Hello from user C in another conversation"},
                headers={"Origin": _trusted_origin()},
            )
            assert sent_c.status_code == 201, sent_c.text
            assert sent_c.json()["message"]["sender_id"] == id_c

            # A receives B's and C's messages, across both conversations,
            # but never receives a notification-feed entry for their own send.
            incoming_a = client_a.get(
                "/api/v1/messaging/incoming-messages",
                params={
                    "after_created_at": baseline_time_a,
                    "after_message_id": "00000000-0000-0000-0000-000000000000",
                },
            )
            assert incoming_a.status_code == 200, incoming_a.text
            incoming_messages = incoming_a.json()["messages"]
            assert {message["body"] for message in incoming_messages} == {
                "Hello back from user B",
                "Hello from user C in another conversation",
            }
            assert len(incoming_messages) == 2
            assert {
                message["conversation_id"] for message in incoming_messages
            } == {conversation_id, conversation_ac_id}
            assert all(
                message["sender_id"] != id_a
                for message in incoming_messages
            )
            assert all(
                message["sender_display_name"]
                for message in incoming_messages
            )

            # Advancing the compound cursor returns only the next message.
            first_incoming = incoming_messages[0]
            next_page = client_a.get(
                "/api/v1/messaging/incoming-messages",
                params={
                    "after_created_at": first_incoming["created_at"],
                    "after_message_id": first_incoming["message_id"],
                },
            )
            assert next_page.status_code == 200, next_page.text
            assert len(next_page.json()["messages"]) == 1
            assert (
                next_page.json()["messages"][0]["message_id"]
                == incoming_messages[1]["message_id"]
            )

            history_a = client_a.get(
                f"/api/v1/messaging/conversations/{conversation_id}/messages"
            )
            history_b = client_b.get(
                f"/api/v1/messaging/conversations/{conversation_id}/messages"
            )
            assert history_a.status_code == 200, history_a.text
            assert history_b.status_code == 200, history_b.text

            expected_bodies = [
                "Hello from user A",
                "Hello back from user B",
            ]
            assert [
                message["body"] for message in history_a.json()["messages"]
            ] == expected_bodies
            assert [
                message["body"] for message in history_b.json()["messages"]
            ] == expected_bodies

            # Reply through the API and verify its persisted preview.
            reply_response = client_b.post(
                f"/api/v1/messaging/conversations/{conversation_id}/messages",
                json={
                    "body": "Replying to user A",
                    "reply_to_message_id": sent_a.json()["message"]["message_id"],
                },
                headers={"Origin": _trusted_origin()},
            )
            assert reply_response.status_code == 201, reply_response.text
            reply_message = reply_response.json()["message"]
            assert reply_message["body"] == "Replying to user A"
            assert reply_message["reply_to_message_id"] == (
                sent_a.json()["message"]["message_id"]
            )

            reply_history = client_a.get(
                f"/api/v1/messaging/conversations/{conversation_id}/messages"
            )
            assert reply_history.status_code == 200, reply_history.text
            reply_item = next(
                item for item in reply_history.json()["messages"]
                if item["message_id"] == reply_message["message_id"]
            )
            assert reply_item["reply_preview"]["available"] is True
            assert reply_item["reply_preview"]["body"] == "Hello from user A"
            assert reply_item["reply_preview"]["sender_id"] == id_a

            # Reject a reply to a message that does not exist.
            invalid_reply = client_b.post(
                f"/api/v1/messaging/conversations/{conversation_id}/messages",
                json={
                    "body": "Invalid reply",
                    "reply_to_message_id": (
                        "00000000-0000-0000-0000-000000000001"
                    ),
                },
                headers={"Origin": _trusted_origin()},
            )
            assert invalid_reply.status_code == 422, invalid_reply.text

            # Forward B's message from A-B into A-C.
            forward_response = client_a.post(
                f"/api/v1/messaging/conversations/{conversation_ac_id}/messages",
                json={
                    "body": "This supplied text must not replace the source",
                    "forwarded_from_message_id": (
                        sent_b.json()["message"]["message_id"]
                    ),
                },
                headers={"Origin": _trusted_origin()},
            )
            assert forward_response.status_code == 201, forward_response.text
            forwarded_message = forward_response.json()["message"]
            assert forwarded_message["body"] == "Hello back from user B"
            assert forwarded_message["forwarded_from_message_id"] == (
                sent_b.json()["message"]["message_id"]
            )

            # Reject forwarding from a conversation the sender cannot access.
            unauthorized_forward = client_c.post(
                f"/api/v1/messaging/conversations/{conversation_ac_id}/messages",
                json={
                    "body": "Unauthorized forward",
                    "forwarded_from_message_id": (
                        sent_b.json()["message"]["message_id"]
                    ),
                },
                headers={"Origin": _trusted_origin()},
            )
            assert unauthorized_forward.status_code == 422, (
                unauthorized_forward.text
            )

            # Reject forwarding into the same conversation as the source.
            same_conversation_forward = client_a.post(
                f"/api/v1/messaging/conversations/{conversation_id}/messages",
                json={
                    "body": "Same conversation forward",
                    "forwarded_from_message_id": (
                        sent_a.json()["message"]["message_id"]
                    ),
                },
                headers={"Origin": _trusted_origin()},
            )
            assert same_conversation_forward.status_code == 422, (
                same_conversation_forward.text
            )

            # A third authenticated account cannot read or send in this chat.
            unauthorized_send = client_c.post(
                f"/api/v1/messaging/conversations/{conversation_id}/messages",
                json={"body": "I am not a participant"},
                headers={"Origin": _trusted_origin()},
            )
            assert unauthorized_send.status_code == 404

            unauthorized_history = client_c.get(
                f"/api/v1/messaging/conversations/{conversation_id}/messages"
            )
            assert unauthorized_history.status_code == 404

            unauthorized_read = client_c.post(
                f"/api/v1/messaging/conversations/{conversation_id}/read",
                headers={"Origin": _trusted_origin()},
            )
            assert unauthorized_read.status_code == 404

            # Verify the database contains exactly the two intended members.
            participants = (
                db.table("nowv_conversation_participants")
                .select("user_id")
                .eq("conversation_id", conversation_id)
                .execute()
                .data
            )
            assert {row["user_id"] for row in participants} == {id_a, id_b}
            assert len(participants) == 2

            # The participant guard must reject adding a third account.
            rejected_third_participant = False
            try:
                db.table("nowv_conversation_participants").insert({
                    "conversation_id": conversation_id,
                    "user_id": id_c,
                }).execute()
            except Exception:
                rejected_third_participant = True

            assert rejected_third_participant, (
                "The database accepted a third conversation participant."
            )

            participants_after = (
                db.table("nowv_conversation_participants")
                .select("user_id")
                .eq("conversation_id", conversation_id)
                .execute()
                .data
            )
            assert {row["user_id"] for row in participants_after} == {
                id_a,
                id_b,
            }
            assert len(participants_after) == 2

            # Exercise real Supabase translation persistence only after the
            # existing unread-count and incoming-feed assertions are complete.
            messaging_repository = SupabaseMessagingRepository(db)

            translated_text = messaging_repository.update_message_translation(
                conversation_id=conversation_id,
                message_id=sent_a.json()["message"]["message_id"],
                translated_text="Sannu daga mai amfani A",
                source_language="Hausa",
                target_language="Mandarin Chinese",
            )
            assert translated_text["body"] == "Hello from user A"
            assert translated_text["translated_text"] == "Sannu daga mai amfani A"
            assert translated_text["source_language"] == "Hausa"
            assert translated_text["target_language"] == "Mandarin Chinese"

            # Exercise real edit, ownership checks, reactions, and soft deletion.
            edited_message = messaging_repository.edit_text_message(
                user_id=id_a,
                conversation_id=conversation_id,
                message_id=sent_a.json()["message"]["message_id"],
                body="Edited by user A",
            )
            assert edited_message["message"]["body"] == "Edited by user A"
            assert edited_message["message"]["edited_at"]
            assert edited_message["message"]["translated_text"] is None

            with pytest.raises(RepositoryRecordNotFoundError):
                messaging_repository.edit_text_message(
                    user_id=id_b,
                    conversation_id=conversation_id,
                    message_id=sent_a.json()["message"]["message_id"],
                    body="Unauthorized edit",
                )

            reaction_a = messaging_repository.add_message_reaction(
                user_id=id_a,
                conversation_id=conversation_id,
                message_id=sent_a.json()["message"]["message_id"],
                emoji="❤️",
            )
            reaction_b = messaging_repository.add_message_reaction(
                user_id=id_b,
                conversation_id=conversation_id,
                message_id=sent_a.json()["message"]["message_id"],
                emoji="👍",
            )
            assert reaction_a is not None
            assert reaction_b is not None
            assert messaging_repository.add_message_reaction(
                user_id=id_b,
                conversation_id=conversation_id,
                message_id=sent_a.json()["message"]["message_id"],
                emoji="👍",
            ) is None
            assert messaging_repository.remove_message_reaction(
                user_id=id_b,
                conversation_id=conversation_id,
                message_id=sent_a.json()["message"]["message_id"],
                emoji="👍",
            ) is True
            assert messaging_repository.remove_message_reaction(
                user_id=id_b,
                conversation_id=conversation_id,
                message_id=sent_a.json()["message"]["message_id"],
                emoji="❤️",
            ) is False
            assert messaging_repository.remove_message_reaction(
                user_id=id_a,
                conversation_id=conversation_id,
                message_id=sent_a.json()["message"]["message_id"],
                emoji="❤️",
            ) is True

            with pytest.raises(RepositoryRecordNotFoundError):
                messaging_repository.delete_message(
                    user_id=id_a,
                    conversation_id=conversation_id,
                    message_id=sent_b.json()["message"]["message_id"],
                )

            deleted_message = messaging_repository.delete_message(
                user_id=id_b,
                conversation_id=conversation_id,
                message_id=sent_b.json()["message"]["message_id"],
            )
            assert deleted_message["message_id"] == (
                sent_b.json()["message"]["message_id"]
            )
            assert deleted_message["deleted_at"]

            deleted_history = client_a.get(
                f"/api/v1/messaging/conversations/{conversation_id}/messages"
            )
            assert deleted_history.status_code == 200, deleted_history.text
            deleted_item = next(
                message
                for message in deleted_history.json()["messages"]
                if message["message_id"] == sent_b.json()["message"]["message_id"]
            )
            assert deleted_item["body"] == "This message was deleted"
            assert deleted_item["deleted_at"]


            # Exercise the real attachment upload and download API against
            # the isolated Supabase private Storage bucket.
            attachment_storage_client = create_client(
                settings.supabase_url,
                settings.supabase_service_key.get_secret_value(),
            )
            attachment_storage = SupabaseAttachmentStorage(
                attachment_storage_client
            )
            attachment_repository = SupabaseMessagingRepository(db)
            attachment_service = MessagingService(
                attachment_repository,
                translation_service=None,
                attachment_storage=attachment_storage,
            )
            app.dependency_overrides[get_messaging_service] = (
                lambda: attachment_service
            )

            photo_bytes = bytes.fromhex("ffd8ff") + b"NowV attachment integration photo"
            attachment_storage_path = None
            try:
                uploaded = client_a.post(
                    f"/api/v1/messaging/conversations/{conversation_id}/attachments",
                    files={
                        "attachment": (
                            "integration-photo.jpg",
                            photo_bytes,
                            "image/jpeg",
                        )
                    },
                    data={"caption": "Original photo caption"},
                    headers={"Origin": _trusted_origin()},
                )
                assert uploaded.status_code == 201, uploaded.text
                uploaded_message = uploaded.json()["message"]
                attachment_message_id = uploaded_message["message_id"]

                assert uploaded_message["message_type"] == "attachment"
                assert uploaded_message["attachment_kind"] == "photo"
                assert uploaded_message["attachment_filename"] == (
                    "integration-photo.jpg"
                )
                assert uploaded_message["attachment_mime_type"] == "image/jpeg"
                assert uploaded_message["attachment_size_bytes"] == len(
                    photo_bytes
                )
                assert uploaded_message["attachment_caption"] == (
                    "Original photo caption"
                )
                assert "attachment_storage_path" not in uploaded_message

                # Persist translation through the real Supabase repository.
                translated_attachment = (
                    attachment_repository.update_attachment_message_translation(
                        conversation_id=conversation_id,
                        message_id=attachment_message_id,
                        translated_text="原始照片说明",
                        source_language="English",
                        target_language="Mandarin Chinese",
                    )
                )
                assert translated_attachment["translated_text"] == "原始照片说明"
                assert translated_attachment["source_language"] == "English"
                assert translated_attachment["target_language"] == (
                    "Mandarin Chinese"
                )
                assert "attachment_storage_path" not in translated_attachment

                # The recipient sees public metadata and the saved translation.
                recipient_history = client_b.get(
                    f"/api/v1/messaging/conversations/{conversation_id}/messages"
                )
                assert recipient_history.status_code == 200, recipient_history.text
                recipient_attachment = next(
                    message
                    for message in recipient_history.json()["messages"]
                    if message["message_id"] == attachment_message_id
                )
                assert recipient_attachment["attachment_filename"] == (
                    "integration-photo.jpg"
                )
                assert recipient_attachment["translated_text"] == "原始照片说明"
                assert "attachment_storage_path" not in recipient_attachment

                # The recipient can download the exact bytes; a non-member cannot.
                downloaded = client_b.get(
                    f"/api/v1/messaging/conversations/{conversation_id}/messages/"
                    f"{attachment_message_id}/attachment"
                )
                assert downloaded.status_code == 200, downloaded.text
                assert downloaded.content == photo_bytes
                assert downloaded.headers["content-type"].startswith("image/jpeg")
                assert downloaded.headers["cache-control"] == "private, no-store"
                assert downloaded.headers["x-content-type-options"] == "nosniff"
                assert "integration-photo.jpg" in downloaded.headers[
                    "content-disposition"
                ]

                forbidden_download = client_c.get(
                    f"/api/v1/messaging/conversations/{conversation_id}/messages/"
                    f"{attachment_message_id}/attachment"
                )
                assert forbidden_download.status_code == 404

                private_attachment = attachment_repository.get_attachment_message(
                    conversation_id=conversation_id,
                    message_id=attachment_message_id,
                )
                assert private_attachment is not None
                attachment_storage_path = private_attachment[
                    "attachment_storage_path"
                ]
                assert attachment_storage_path.startswith(
                    f"{conversation_id}/"
                )
                assert attachment_storage.read(
                    attachment_storage_path
                ) == photo_bytes
            finally:
                app.dependency_overrides.pop(get_messaging_service, None)
                if attachment_storage_path is not None:
                    attachment_storage.delete(attachment_storage_path)

            # Store a real temporary audio file, then persist its private path.
            voice_storage = PrivateVoiceStorage(tmp_path / "private-voice")
            audio_bytes = b"NowV local voice integration audio"
            storage_path = voice_storage.save(
                conversation_id=conversation_id,
                mime_type="audio/webm",
                content=audio_bytes,
            )
            try:
                created_voice = messaging_repository.create_voice_message(
                    conversation_id=conversation_id,
                    sender_id=id_a,
                    storage_path=storage_path,
                    mime_type="audio/webm",
                    duration_ms=4200,
                )
                assert created_voice["body"] == "Voice message"
                assert created_voice["message_type"] == "voice"
                assert "audio_storage_path" not in created_voice

                translated_voice = (
                    messaging_repository.update_voice_message_translation(
                        conversation_id=conversation_id,
                        message_id=created_voice["message_id"],
                        transcription="Hello from a local voice note",
                        transcription_language="English",
                        translated_text="你好，来自语音消息",
                        source_language="English",
                        target_language="Mandarin Chinese",
                    )
                )
                assert translated_voice["body"] == "Voice message"
                assert translated_voice["transcription"] == (
                    "Hello from a local voice note"
                )
                assert translated_voice["transcription_language"] == "English"
                assert translated_voice["translated_text"] == (
                    "你好，来自语音消息"
                )
                assert translated_voice["source_language"] == "English"
                assert translated_voice["target_language"] == (
                    "Mandarin Chinese"
                )
                assert "audio_storage_path" not in translated_voice

                # Only the private playback lookup may return the storage path.
                private_voice = messaging_repository.get_voice_message(
                    conversation_id=conversation_id,
                    message_id=created_voice["message_id"],
                )
                assert private_voice is not None
                assert private_voice["audio_storage_path"] == storage_path
                assert private_voice["audio_mime_type"] == "audio/webm"
                assert voice_storage.read(storage_path) == audio_bytes
            finally:
                voice_storage.delete(storage_path)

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
                "Could not clean up temporary messaging test accounts: "
                + cleanup.stderr
            )
