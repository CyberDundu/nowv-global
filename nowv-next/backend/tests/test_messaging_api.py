from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import (
    get_current_session,
    get_marketplace_product_service,
    get_messaging_service,
    require_trusted_origin,
)
from app.main import app
from app.services.messaging import (
    ConversationNotFoundError,
    InvalidMessagingInputError,
    RecipientNotFoundError,
)


USER_ID = "NOWV-API1234"
OTHER_USER_ID = "NOWV-OTHER001"
CONVERSATION_ID = "5ce4a2a8-0c01-4d5a-9c93-6a237e4f0123"


class FakeMessagingService:
    def __init__(self):
        self.search_calls = []
        self.create_conversation_calls = []
        self.list_conversations_calls = []
        self.send_calls = []
        self.product_share_calls = []
        self.product_share_error = None
        self.product_share_result = {
            "message_id": "22222222-2222-4222-8222-222222222222",
            "conversation_id": CONVERSATION_ID,
            "sender_id": USER_ID,
            "body": "Product shared",
            "message_type": "product",
        }
        self.history_calls = []
        self.message_update_calls = []
        self.message_update_error = None
        self.message_update_result = {
            "server_time": "2026-12-06T12:00:00+00:00",
            "messages": [],
        }

        self.create_error = None
        self.send_error = None
        self.history_error = None
        self.incoming_calls = []
        self.incoming_error = None
        self.incoming_result = {
            "server_time": "2026-11-25T14:00:00+00:00",
            "messages": [],
        }
        self.presence_calls = []
        self.typing_calls = []
        self.typing_result = False
        self.read_calls = []
        self.read_error = None
        self.voice_send_calls = []
        self.voice_translation_calls = []
        self.voice_audio_calls = []
        self.voice_send_error = None
        self.voice_audio_error = None
        self.attachment_send_calls = []
        self.attachment_send_error = None
        self.attachment_download_calls = []
        self.attachment_download_error = None
        self.message_action_calls = []
        self.message_action_error = None
        self.edit_result = {
            "message_id": "1b753c1f-42a0-4b5c-9e1b-2a1e4c7d8901",
            "conversation_id": CONVERSATION_ID,
            "sender_id": USER_ID,
            "body": "Edited message",
            "edited_at": "2026-11-27T15:00:00+00:00",
        }
        self.delete_result = {
            "message_id": "1b753c1f-42a0-4b5c-9e1b-2a1e4c7d8901",
            "deleted_at": "2026-11-27T15:01:00+00:00",
        }
        self.add_reaction_result = {
            "reaction_id": "11111111-1111-4111-8111-111111111111",
            "conversation_id": CONVERSATION_ID,
            "message_id": "1b753c1f-42a0-4b5c-9e1b-2a1e4c7d8901",
            "user_id": USER_ID,
            "emoji": "👍",
            "created_at": "2026-11-27T15:02:00+00:00",
        }
        self.remove_reaction_result = True

    def edit_text_message(self, **kwargs):
        self.message_action_calls.append({"action": "edit", **kwargs})
        if self.message_action_error:
            raise self.message_action_error
        return self.edit_result
    def delete_message(self, **kwargs):
        self.message_action_calls.append({"action": "delete", **kwargs})
        if self.message_action_error:
            raise self.message_action_error
        return self.delete_result
    def hide_message_for_me(self, **kwargs):
        self.message_action_calls.append({"action": "hide_message_for_me", **kwargs})
        if self.message_action_error:
            raise self.message_action_error
        return True
    def hide_conversation_for_me(self, **kwargs):
        self.message_action_calls.append({"action": "hide_conversation_for_me", **kwargs})
        if self.message_action_error:
            raise self.message_action_error
        return True
    def add_message_reaction(self, **kwargs):
        self.message_action_calls.append({"action": "add_reaction", **kwargs})
        if self.message_action_error:
            raise self.message_action_error
        return self.add_reaction_result
    def remove_message_reaction(self, **kwargs):
        self.message_action_calls.append({"action": "remove_reaction", **kwargs})
        if self.message_action_error:
            raise self.message_action_error
        return self.remove_reaction_result
    def send_attachment_message(self, **kwargs):
        self.attachment_send_calls.append(kwargs)
        if self.attachment_send_error:
            raise self.attachment_send_error
        return {
            "message_id": "1b753c1f-42a0-4b5c-9e1b-2a1e4c7d8901",
            "conversation_id": kwargs["conversation_id"],
            "sender_id": kwargs["current_user_id"],
            "body": "Attachment",
            "message_type": "attachment",
            "attachment_filename": kwargs["filename"],
        }

    def get_attachment(self, **kwargs):
        self.attachment_download_calls.append(kwargs)
        if self.attachment_download_error:
            raise self.attachment_download_error
        return b"private attachment", "image/jpeg", "product photo.jpg"

    def send_voice_message(self, **kwargs):
        self.voice_send_calls.append(kwargs)
        if self.voice_send_error:
            raise self.voice_send_error
        return {
            "message_id": "1b753c1f-42a0-4b5c-9e1b-2a1e4c7d8901",
            "conversation_id": kwargs["conversation_id"],
            "sender_id": kwargs["current_user_id"],
            "body": "Voice message",
            "message_type": "voice",
            "audio_duration_ms": kwargs["duration_ms"],
        }

    def transcribe_voice_message_after_save(self, **kwargs):
        self.voice_translation_calls.append(kwargs)

    def get_voice_audio(self, **kwargs):
        self.voice_audio_calls.append(kwargs)
        if self.voice_audio_error:
            raise self.voice_audio_error
        return b"fake-audio", "audio/webm"

    def list_incoming_messages(self, **kwargs):
        self.incoming_calls.append(kwargs)
        if self.incoming_error:
            raise self.incoming_error
        return self.incoming_result

    def record_presence(self, **kwargs):
        self.presence_calls.append(kwargs)

    def set_typing_status(self, **kwargs):
        self.typing_calls.append({"action": "set", **kwargs})

    def get_peer_typing_status(self, **kwargs):
        self.typing_calls.append({"action": "get", **kwargs})
        return self.typing_result

    def mark_conversation_read(self, **kwargs):
        self.read_calls.append(kwargs)
        if self.read_error:
            raise self.read_error

    def search_users(self, **kwargs):
        self.search_calls.append(kwargs)
        return [{
            "nowv_id": OTHER_USER_ID,
            "username": "other_user",
            "display_name": "Other User",
            "preferred_lang": "English",
        }]

    def create_or_get_direct_conversation(self, **kwargs):
        self.create_conversation_calls.append(kwargs)
        if self.create_error:
            raise self.create_error
        return {
            "conversation_id": CONVERSATION_ID,
            "created": True,
            "other_user": {
                "nowv_id": OTHER_USER_ID,
                "username": "other_user",
                "display_name": "Other User",
                "preferred_lang": "English",
            },
        }

    def list_conversations(self, **kwargs):
        self.list_conversations_calls.append(kwargs)
        return []

    def send_message(self, **kwargs):
        self.send_calls.append(kwargs)
        if self.send_error:
            raise self.send_error
        return {
            "message_id": "1b753c1f-42a0-4b5c-9e1b-2a1e4c7d8901",
            "conversation_id": kwargs["conversation_id"],
            "sender_id": kwargs["current_user_id"],
            "body": kwargs["body"],
        }

    def translate_text_message_after_save(self, **kwargs):
        if not hasattr(self, "translation_calls"):
            self.translation_calls = []
        self.translation_calls.append(kwargs)

    def send_product_share_message(self, **kwargs):
        self.product_share_calls.append(kwargs)
        if self.product_share_error:
            raise self.product_share_error
        return self.product_share_result

    def list_message_updates(self, **kwargs):
        self.message_update_calls.append(kwargs)
        if self.message_update_error:
            raise self.message_update_error
        return self.message_update_result

    def list_messages(self, **kwargs):
        self.history_calls.append(kwargs)
        if self.history_error:
            raise self.history_error
        return [{
            "message_id": "1b753c1f-42a0-4b5c-9e1b-2a1e4c7d8901",
            "conversation_id": CONVERSATION_ID,
            "sender_id": USER_ID,
            "body": "Hello",
        }]


@pytest.fixture
def client():
    service = FakeMessagingService()
    session = SimpleNamespace(user_id=USER_ID)

    marketplace_products = object()
    service.marketplace_products_dependency = marketplace_products

    app.dependency_overrides[get_current_session] = lambda: session
    app.dependency_overrides[get_messaging_service] = lambda: service
    app.dependency_overrides[get_marketplace_product_service] = (
        lambda: marketplace_products
    )
    app.dependency_overrides[require_trusted_origin] = lambda: None

    with TestClient(app) as test_client:
        yield test_client, service

    app.dependency_overrides.clear()


def test_search_users_uses_authenticated_user(client):
    test_client, service = client

    response = test_client.get(
        "/api/v1/messaging/users",
        params={"query": "oth", "limit": 10},
    )

    assert response.status_code == 200
    assert response.json()["users"][0]["nowv_id"] == OTHER_USER_ID
    assert service.search_calls == [{
        "current_user_id": USER_ID,
        "query": "oth",
        "limit": 10,
    }]


def test_search_users_rejects_short_query(client):
    test_client, service = client

    response = test_client.get(
        "/api/v1/messaging/users",
        params={"query": "a"},
    )

    assert response.status_code == 422
    assert service.search_calls == []


def test_create_conversation_uses_authenticated_user(client):
    test_client, service = client

    response = test_client.post(
        "/api/v1/messaging/conversations",
        json={"other_user_id": OTHER_USER_ID},
    )

    assert response.status_code == 201
    assert response.json()["conversation"]["conversation_id"] == (
        CONVERSATION_ID
    )
    assert service.create_conversation_calls == [{
        "current_user_id": USER_ID,
        "other_user_id": OTHER_USER_ID,
    }]


def test_create_conversation_rejects_unknown_recipient(client):
    test_client, service = client
    service.create_error = RecipientNotFoundError()

    response = test_client.post(
        "/api/v1/messaging/conversations",
        json={"other_user_id": "NOWV-MISSING001"},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Recipient not found."


def test_create_conversation_rejects_client_supplied_user_id(client):
    test_client, service = client

    response = test_client.post(
        "/api/v1/messaging/conversations",
        json={
            "other_user_id": OTHER_USER_ID,
            "user_id": "NOWV-ATTACKER001",
        },
    )

    assert response.status_code == 422
    assert service.create_conversation_calls == []


def test_list_conversations_uses_authenticated_user(client):
    test_client, service = client

    response = test_client.get(
        "/api/v1/messaging/conversations",
        params={"limit": 25},
    )

    assert response.status_code == 200
    assert response.json() == {"conversations": []}
    assert service.list_conversations_calls == [{
        "current_user_id": USER_ID,
        "limit": 25,
    }]


def test_send_message_uses_authenticated_sender(client):
    test_client, service = client

    response = test_client.post(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/messages",
        json={"body": "Hello from the API"},
    )

    assert response.status_code == 201
    assert response.json()["message"]["sender_id"] == USER_ID
    assert "translated_text" not in response.json()["message"]
    assert service.translation_calls == [{
        "message": response.json()["message"],
        "conversation_id": CONVERSATION_ID,
        "sender_id": USER_ID,
        "source_language": None,
    }]
    assert service.send_calls == [{
        "current_user_id": USER_ID,
        "conversation_id": CONVERSATION_ID,
        "body": "Hello from the API",
    }]


def test_send_message_forwards_reply_message_id(client):
    test_client, service = client
    reply_id = "1b753c1f-42a0-4b5c-9e1b-2a1e4c7d8901"

    response = test_client.post(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/messages",
        json={
            "body": "A reply from the API",
            "reply_to_message_id": reply_id,
        },
    )

    assert response.status_code == 201
    assert service.send_calls == [{
        "current_user_id": USER_ID,
        "conversation_id": CONVERSATION_ID,
        "body": "A reply from the API",
        "reply_to_message_id": reply_id,
    }]


def test_send_message_forwards_forwarded_message_id(client):
    test_client, service = client
    forwarded_id = "2c864d20-51b7-4c6a-8d3e-9f1234567890"

    response = test_client.post(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/messages",
        json={
            "body": "Forwarded message",
            "forwarded_from_message_id": forwarded_id,
        },
    )

    assert response.status_code == 201
    assert service.send_calls == [{
        "current_user_id": USER_ID,
        "conversation_id": CONVERSATION_ID,
        "body": "Forwarded message",
        "forwarded_from_message_id": forwarded_id,
    }]


def test_send_message_rejects_client_supplied_sender_id(client):
    test_client, service = client

    response = test_client.post(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/messages",
        json={
            "body": "Spoofed message",
            "sender_id": "NOWV-ATTACKER001",
        },
    )

    assert response.status_code == 422
    assert service.send_calls == []


def test_send_message_returns_not_found_for_non_member(client):
    test_client, service = client
    service.send_error = ConversationNotFoundError()

    response = test_client.post(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/messages",
        json={"body": "Unauthorized"},
    )

    assert response.status_code == 404
    assert service.send_calls


def test_send_message_rejects_oversized_body(client):
    test_client, service = client

    response = test_client.post(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/messages",
        json={"body": "x" * 4001},
    )

    assert response.status_code == 422
    assert service.send_calls == []


def test_upload_voice_message_uses_authenticated_user(client):
    test_client, service = client
    response = test_client.post(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/voice",
        files={"audio": ("note.webm", b"audio-data", "audio/webm")},
        data={"duration_ms": "4200"},
    )
    assert response.status_code == 201
    assert response.json()["message"]["message_type"] == "voice"
    assert service.voice_send_calls == [{
        "current_user_id": USER_ID,
        "conversation_id": CONVERSATION_ID,
        "mime_type": "audio/webm",
        "duration_ms": 4200,
        "content": b"audio-data",
    }]
    assert service.voice_translation_calls == [{
        "message": response.json()["message"],
        "conversation_id": CONVERSATION_ID,
        "sender_id": USER_ID,
        "source_language": None,
        "mime_type": "audio/webm",
        "content": b"audio-data",
    }]


def test_upload_voice_message_rejects_unsupported_type(client):
    test_client, service = client
    response = test_client.post(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/voice",
        files={"audio": ("note.txt", b"not-audio", "text/plain")},
        data={"duration_ms": "1000"},
    )
    assert response.status_code == 415
    assert service.voice_send_calls == []


def test_upload_voice_message_rejects_non_member(client):
    test_client, service = client
    service.voice_send_error = ConversationNotFoundError()
    response = test_client.post(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/voice",
        files={"audio": ("note.webm", b"audio-data", "audio/webm")},
        data={"duration_ms": "1000"},
    )
    assert response.status_code == 404


def test_get_voice_audio_uses_authenticated_user_and_private_headers(client):
    test_client, service = client
    message_id = "1b753c1f-42a0-4b5c-9e1b-2a1e4c7d8901"
    response = test_client.get(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}"
        f"/messages/{message_id}/audio"
    )
    assert response.status_code == 200
    assert response.content == b"fake-audio"
    assert response.headers["content-type"] == "audio/webm"
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert service.voice_audio_calls == [{
        "current_user_id": USER_ID,
        "conversation_id": CONVERSATION_ID,
        "message_id": message_id,
    }]


def test_get_voice_audio_hides_non_member_conversations(client):
    test_client, service = client
    service.voice_audio_error = ConversationNotFoundError()
    message_id = "1b753c1f-42a0-4b5c-9e1b-2a1e4c7d8901"
    response = test_client.get(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}"
        f"/messages/{message_id}/audio"
    )
    assert response.status_code == 404


def test_list_messages_uses_authenticated_user(client):
    test_client, service = client

    response = test_client.get(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/messages",
        params={"offset": 10, "limit": 20},
    )

    assert response.status_code == 200
    assert response.json()["messages"][0]["body"] == "Hello"
    assert service.history_calls == [{
        "current_user_id": USER_ID,
        "conversation_id": CONVERSATION_ID,
        "offset": 10,
        "limit": 20,
    }]


def test_list_messages_returns_not_found_for_non_member(client):
    test_client, service = client
    service.history_error = ConversationNotFoundError()

    response = test_client.get(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/messages"
    )

    assert response.status_code == 404
    assert service.history_calls


def test_list_message_updates_uses_authenticated_user_and_cursor(client):
    test_client, service = client
    response = test_client.get(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/message-updates",
        params={"since": "2026-12-06T11:59:00+00:00"},
    )
    assert response.status_code == 200
    assert response.json() == service.message_update_result
    assert service.message_update_calls[0]["current_user_id"] == USER_ID
    assert service.message_update_calls[0]["conversation_id"] == CONVERSATION_ID


def test_list_message_updates_returns_not_found_for_non_member(client):
    test_client, service = client
    service.message_update_error = ConversationNotFoundError()
    response = test_client.get(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/message-updates",
        params={"since": "2026-12-06T11:59:00+00:00"},
    )
    assert response.status_code == 404


def test_list_message_updates_rejects_invalid_cursor(client):
    test_client, _ = client
    response = test_client.get(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/message-updates",
        params={"since": "not-a-date"},
    )
    assert response.status_code == 422


def test_list_incoming_messages_uses_authenticated_user_and_cursor(client):
    test_client, service = client
    response = test_client.get(
        "/api/v1/messaging/incoming-messages",
        params={
            "after_created_at": "2026-11-25T14:00:00+00:00",
            "after_message_id": "11111111-1111-4111-8111-111111111111",
        },
    )

    assert response.status_code == 200
    assert response.json() == service.incoming_result
    call = service.incoming_calls[0]
    assert call["current_user_id"] == USER_ID
    assert call["after_created_at"].isoformat() == "2026-11-25T14:00:00+00:00"
    assert str(call["after_message_id"]) == (
        "11111111-1111-4111-8111-111111111111"
    )
    assert len(service.incoming_calls) == 1


def test_list_incoming_messages_establishes_baseline(client):
    test_client, service = client
    response = test_client.get(
        "/api/v1/messaging/incoming-messages"
    )

    assert response.status_code == 200
    assert response.json() == service.incoming_result
    assert service.incoming_calls == [{
        "current_user_id": USER_ID,
        "after_created_at": None,
        "after_message_id": None,
    }]


def test_list_incoming_messages_rejects_incomplete_cursor(client):
    test_client, service = client
    response = test_client.get(
        "/api/v1/messaging/incoming-messages",
        params={"after_created_at": "2026-11-25T14:00:00+00:00"},
    )

    assert response.status_code == 422
    assert service.incoming_calls == []


def test_list_incoming_messages_rejects_invalid_query_types(client):
    test_client, service = client
    response = test_client.get(
        "/api/v1/messaging/incoming-messages",
        params={
            "after_created_at": "not-a-timestamp",
            "after_message_id": "not-a-uuid",
        },
    )

    assert response.status_code == 422
    assert service.incoming_calls == []


def test_messaging_requires_authenticated_session():
    app.dependency_overrides.clear()

    with TestClient(app) as test_client:
        response = test_client.get(
            "/api/v1/messaging/users",
            params={"query": "oth"},
        )

    assert response.status_code == 401
    app.dependency_overrides.clear()


def test_messaging_write_requires_trusted_origin():
    service = FakeMessagingService()
    app.dependency_overrides.clear()
    app.dependency_overrides[get_current_session] = (
        lambda: SimpleNamespace(user_id=USER_ID)
    )
    app.dependency_overrides[get_messaging_service] = lambda: service

    try:
        with TestClient(app) as test_client:
            response = test_client.post(
                "/api/v1/messaging/conversations",
                json={"other_user_id": OTHER_USER_ID},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 403
    assert service.create_conversation_calls == []


def test_record_presence_uses_authenticated_user_and_returns_204(client):
    test_client, service = client
    response = test_client.post("/api/v1/messaging/presence")
    assert response.status_code == 204
    assert response.content == b""
    assert service.presence_calls == [{"current_user_id": USER_ID}]


def test_set_conversation_typing_uses_authenticated_user(client):
    test_client, service = client
    response = test_client.post(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/typing",
        json={"is_typing": True},
    )
    assert response.status_code == 204
    assert service.typing_calls == [{
        "action": "set",
        "current_user_id": USER_ID,
        "conversation_id": CONVERSATION_ID,
        "is_typing": True,
    }]


def test_get_conversation_typing_returns_peer_status(client):
    test_client, service = client
    service.typing_result = True

    response = test_client.get(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/typing"
    )

    assert response.status_code == 200
    assert response.json() == {"is_typing": True}
    assert service.typing_calls == [{
        "action": "get",
        "current_user_id": USER_ID,
        "conversation_id": CONVERSATION_ID,
    }]


def test_conversation_typing_rejects_invalid_uuid(client):
    test_client, service = client
    response = test_client.get("/api/v1/messaging/conversations/invalid/typing")
    assert response.status_code == 422
    assert service.typing_calls == []


def test_mark_conversation_read_uses_authenticated_user_and_returns_204(client):
    test_client, service = client
    response = test_client.post(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/read"
    )
    assert response.status_code == 204
    assert response.content == b""
    assert service.read_calls == [{
        "current_user_id": USER_ID,
        "conversation_id": CONVERSATION_ID,
    }]


def test_mark_conversation_read_returns_not_found_for_non_member(client):
    test_client, service = client
    service.read_error = ConversationNotFoundError()
    response = test_client.post(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/read"
    )
    assert response.status_code == 404
    assert response.json()["detail"] == "Conversation not found."
    assert service.read_calls


def test_mark_conversation_read_rejects_invalid_conversation_id(client):
    test_client, service = client
    service.read_error = InvalidMessagingInputError("Invalid conversation ID.")
    response = test_client.post(
        "/api/v1/messaging/conversations/not-a-uuid/read"
    )
    assert response.status_code == 422
    assert service.read_calls


def test_upload_attachment_uses_authenticated_user_and_file_content(client):
    test_client, service = client
    response = test_client.post(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/attachments",
        files={
            "attachment": (
                "product photo.jpg",
                b"jpeg-content",
                "application/octet-stream",
            )
        },
        data={
            "caption": "A product photo",
            "source_language": "English",
        },
    )

    assert response.status_code == 201
    assert response.json()["message"]["message_type"] == "attachment"
    assert service.attachment_send_calls == [{
        "current_user_id": USER_ID,
        "conversation_id": CONVERSATION_ID,
        "filename": "product photo.jpg",
        "content": b"jpeg-content",
        "caption": "A product photo",
        "source_language": "English",
    }]


def test_upload_attachment_rejects_oversized_file(client, monkeypatch):
    from app.api import messaging as messaging_api

    test_client, service = client
    monkeypatch.setattr(messaging_api, "MAX_ATTACHMENT_BYTES", 8)

    response = test_client.post(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/attachments",
        files={"attachment": ("large.jpg", b"x" * 9, "image/jpeg")},
    )

    assert response.status_code == 413
    assert service.attachment_send_calls == []


def test_upload_attachment_maps_invalid_input_to_422(client):
    test_client, service = client
    service.attachment_send_error = InvalidMessagingInputError(
        "Unsupported attachment format."
    )

    response = test_client.post(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/attachments",
        files={"attachment": ("bad.exe", b"content", "application/octet-stream")},
    )

    assert response.status_code == 422


def test_upload_attachment_hides_non_member_conversation(client):
    test_client, service = client
    service.attachment_send_error = ConversationNotFoundError()

    response = test_client.post(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/attachments",
        files={"attachment": ("photo.jpg", b"content", "image/jpeg")},
    )

    assert response.status_code == 404


def test_get_attachment_uses_authenticated_user_and_private_headers(client):
    test_client, service = client
    message_id = "1b753c1f-42a0-4b5c-9e1b-2a1e4c7d8901"

    response = test_client.get(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}"
        f"/messages/{message_id}/attachment"
    )

    assert response.status_code == 200
    assert response.content == b"private attachment"
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-disposition"] == (
        "attachment; filename*=UTF-8''product%20photo.jpg"
    )
    assert service.attachment_download_calls == [{
        "current_user_id": USER_ID,
        "conversation_id": CONVERSATION_ID,
        "message_id": message_id,
    }]


def test_get_attachment_hides_non_member_conversation(client):
    test_client, service = client
    service.attachment_download_error = ConversationNotFoundError()

    response = test_client.get(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}"
        "/messages/1b753c1f-42a0-4b5c-9e1b-2a1e4c7d8901/attachment"
    )

    assert response.status_code == 404


def test_get_attachment_maps_invalid_message_to_422(client):
    test_client, service = client
    service.attachment_download_error = InvalidMessagingInputError(
        "Invalid message."
    )

    response = test_client.get(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}"
        "/messages/not-a-uuid/attachment"
    )

    assert response.status_code == 422


def test_attachment_upload_requires_trusted_origin():
    service = FakeMessagingService()
    app.dependency_overrides.clear()
    app.dependency_overrides[get_current_session] = (
        lambda: SimpleNamespace(user_id=USER_ID)
    )
    app.dependency_overrides[get_messaging_service] = lambda: service

    try:
        with TestClient(app) as test_client:
            response = test_client.post(
                f"/api/v1/messaging/conversations/{CONVERSATION_ID}/attachments",
                files={"attachment": ("photo.jpg", b"content", "image/jpeg")},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 403
    assert service.attachment_send_calls == []

MESSAGE_ID = "1b753c1f-42a0-4b5c-9e1b-2a1e4c7d8901"


def test_edit_message_uses_authenticated_user(client):
    test_client, service = client
    response = test_client.patch(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/messages/{MESSAGE_ID}",
        json={"body": "Edited message"},
    )
    assert response.status_code == 200
    assert response.json()["message"]["body"] == "Edited message"
    assert service.message_action_calls == [{
        "action": "edit",
        "current_user_id": USER_ID,
        "conversation_id": CONVERSATION_ID,
        "message_id": MESSAGE_ID,
        "body": "Edited message",
    }]


def test_edit_message_rejects_client_supplied_identity(client):
    test_client, service = client
    response = test_client.patch(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/messages/{MESSAGE_ID}",
        json={"body": "Edited", "sender_id": "NOWV-ATTACKER001"},
    )
    assert response.status_code == 422
    assert service.message_action_calls == []


def test_edit_message_maps_non_member_to_not_found(client):
    test_client, service = client
    service.message_action_error = ConversationNotFoundError()
    response = test_client.patch(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/messages/{MESSAGE_ID}",
        json={"body": "Edited"},
    )
    assert response.status_code == 404


def test_delete_message_uses_authenticated_user_and_returns_soft_delete(client):
    test_client, service = client
    response = test_client.delete(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/messages/{MESSAGE_ID}"
    )
    assert response.status_code == 200
    assert response.json() == {"message": service.delete_result}
    assert "storage_path" not in response.text
    assert service.message_action_calls == [{
        "action": "delete",
        "current_user_id": USER_ID,
        "conversation_id": CONVERSATION_ID,
        "message_id": MESSAGE_ID,
    }]


def test_delete_message_maps_non_member_to_not_found(client):
    test_client, service = client
    service.message_action_error = ConversationNotFoundError()
    response = test_client.delete(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/messages/{MESSAGE_ID}"
    )
    assert response.status_code == 404


def test_add_message_reaction_uses_authenticated_user(client):
    test_client, service = client
    response = test_client.post(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/messages/{MESSAGE_ID}/reactions",
        json={"emoji": "👍"},
    )
    assert response.status_code == 200
    assert response.json()["reaction"]["emoji"] == "👍"
    assert service.message_action_calls == [{
        "action": "add_reaction",
        "current_user_id": USER_ID,
        "conversation_id": CONVERSATION_ID,
        "message_id": MESSAGE_ID,
        "emoji": "👍",
    }]


def test_add_message_reaction_duplicate_is_idempotent(client):
    test_client, service = client
    service.add_reaction_result = None
    response = test_client.post(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/messages/{MESSAGE_ID}/reactions",
        json={"emoji": "👍"},
    )
    assert response.status_code == 200
    assert response.json() == {"reaction": None}


def test_add_message_reaction_rejects_extra_identity_fields(client):
    test_client, service = client
    response = test_client.post(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/messages/{MESSAGE_ID}/reactions",
        json={"emoji": "👍", "user_id": "NOWV-ATTACKER001"},
    )
    assert response.status_code == 422
    assert service.message_action_calls == []


def test_remove_message_reaction_uses_authenticated_user(client):
    test_client, service = client
    response = test_client.request(
        "DELETE",
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/messages/{MESSAGE_ID}/reactions",
        json={"emoji": "👍"},
    )
    assert response.status_code == 200
    assert response.json() == {"removed": True}
    assert service.message_action_calls == [{
        "action": "remove_reaction",
        "current_user_id": USER_ID,
        "conversation_id": CONVERSATION_ID,
        "message_id": MESSAGE_ID,
        "emoji": "👍",
    }]


@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [
        ("PATCH", f"/api/v1/messaging/conversations/{CONVERSATION_ID}/messages/{MESSAGE_ID}", {"body": "Edited"}),
        ("DELETE", f"/api/v1/messaging/conversations/{CONVERSATION_ID}/messages/{MESSAGE_ID}", None),
        ("POST", f"/api/v1/messaging/conversations/{CONVERSATION_ID}/messages/{MESSAGE_ID}/reactions", {"emoji": "👍"}),
        ("DELETE", f"/api/v1/messaging/conversations/{CONVERSATION_ID}/messages/{MESSAGE_ID}/reactions", {"emoji": "👍"}),
    ],
)
def test_message_action_writes_require_trusted_origin(method, path, payload):
    service = FakeMessagingService()
    app.dependency_overrides.clear()
    app.dependency_overrides[get_current_session] = (
        lambda: SimpleNamespace(user_id=USER_ID)
    )
    app.dependency_overrides[get_messaging_service] = lambda: service
    try:
        with TestClient(app) as test_client:
            response = test_client.request(method, path, json=payload)
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 403
    assert service.message_action_calls == []


PRODUCT_ID = "33333333-3333-4333-8333-333333333333"


def test_share_product_uses_authenticated_sender_and_marketplace_service(client):
    test_client, service = client
    response = test_client.post(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/product-shares",
        json={"product_id": PRODUCT_ID},
    )

    assert response.status_code == 201
    assert response.json() == {"message": service.product_share_result}
    assert service.product_share_calls == [{
        "current_user_id": USER_ID,
        "conversation_id": CONVERSATION_ID,
        "product_id": PRODUCT_ID,
        "marketplace_product_service": service.marketplace_products_dependency,
    }]


def test_share_product_rejects_client_supplied_identity(client):
    test_client, service = client
    response = test_client.post(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/product-shares",
        json={
            "product_id": PRODUCT_ID,
            "sender_id": "NOWV-ATTACKER001",
        },
    )

    assert response.status_code == 422
    assert service.product_share_calls == []


def test_share_product_rejects_invalid_product_id_length(client):
    test_client, service = client
    response = test_client.post(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/product-shares",
        json={"product_id": "not-a-product-id"},
    )

    assert response.status_code == 422
    assert service.product_share_calls == []


def test_share_product_maps_invalid_product_to_422(client):
    test_client, service = client
    service.product_share_error = InvalidMessagingInputError(
        "This product cannot be shared in this conversation."
    )

    response = test_client.post(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/product-shares",
        json={"product_id": PRODUCT_ID},
    )

    assert response.status_code == 422


def test_share_product_maps_non_member_to_404(client):
    test_client, service = client
    service.product_share_error = ConversationNotFoundError()

    response = test_client.post(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/product-shares",
        json={"product_id": PRODUCT_ID},
    )

    assert response.status_code == 404


def test_share_product_maps_service_unavailable_to_503(client):
    test_client, service = client
    service.product_share_error = RuntimeError("internal details")

    response = test_client.post(
        f"/api/v1/messaging/conversations/{CONVERSATION_ID}/product-shares",
        json={"product_id": PRODUCT_ID},
    )

    assert response.status_code == 503
    assert "internal details" not in response.text


def test_product_share_requires_trusted_origin():
    service = FakeMessagingService()
    marketplace_products = object()
    app.dependency_overrides.clear()
    app.dependency_overrides[get_current_session] = (
        lambda: SimpleNamespace(user_id=USER_ID)
    )
    app.dependency_overrides[get_messaging_service] = lambda: service
    app.dependency_overrides[get_marketplace_product_service] = (
        lambda: marketplace_products
    )

    try:
        with TestClient(app) as test_client:
            response = test_client.post(
                f"/api/v1/messaging/conversations/{CONVERSATION_ID}/product-shares",
                json={"product_id": PRODUCT_ID},
            )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 403
    assert service.product_share_calls == []
