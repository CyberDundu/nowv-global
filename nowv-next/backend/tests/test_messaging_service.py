from datetime import datetime, timezone
from uuid import UUID

import pytest

from app.repositories.messaging_errors import (
    RepositoryInvalidInputError,
    RepositoryRecordNotFoundError,
)
from app.services.messaging import (
    ConversationNotFoundError,
    InvalidMessagingInputError,
    MessagingService,
    RecipientNotFoundError,
)


USER_ID = "NOWV-API1234"
OTHER_USER_ID = "NOWV-OTHER001"
CONVERSATION_ID = "5ce4a2a8-0c01-4d5a-9c93-6a237e4f0123"
MESSAGE_ID = "1b753c1f-42a0-4b5c-9e1b-2a1e4c7d8901"


def profile(user_id=OTHER_USER_ID):
    return {
        "nowv_id": user_id,
        "username": "other_user",
        "display_name": "Other User",
        "preferred_lang": "English",
        "email": "private@example.com",
    }


class FakeMessagingRepository:
    def __init__(self):
        self.users = {
            USER_ID: profile(USER_ID),
            OTHER_USER_ID: profile(),
        }
        self.direct_conversation = {
            "direct_user_low": USER_ID,
            "direct_user_high": OTHER_USER_ID,
        }
        self.memberships = {(CONVERSATION_ID, USER_ID)}
        self.search_calls = []
        self.conversation_calls = []
        self.message_calls = []
        self.translation_calls = []
        self.history_calls = []
        self.message_update_calls = []
        self.message_updates_result = {
            "server_time": "2026-12-06T12:00:00+00:00",
            "messages": [],
        }
        self.conversations = []
        self.messages = []
        self.reference_messages = {}
        self.created_message = None
        self.read_calls = []
        self.presence_calls = []
        self.typing_calls = []
        self.typing_result = False
        self.read_result = True
        self.incoming_calls = []
        self.incoming_result = {
            "server_time": "2026-11-25T14:00:00+00:00",
            "messages": [],
        }
        self.action_calls = []
        self.edit_result = None
        self.delete_result = None
        self.add_reaction_result = None
        self.remove_reaction_result = True

    def search_users(self, *, current_user_id, username_prefix, limit=20):
        self.search_calls.append({
            "current_user_id": current_user_id,
            "username_prefix": username_prefix,
            "limit": limit,
        })
        return [
            user for user_id, user in self.users.items()
            if user_id != current_user_id
            and (user.get("username") or "").startswith(username_prefix)
        ][:limit]

    def get_user_profile(self, user_id):
        return self.users.get(user_id)

    def get_conversation(self, conversation_id):
        if conversation_id != CONVERSATION_ID:
            return None
        return self.direct_conversation

    def create_or_get_direct_conversation(self, *, user_id, other_user_id):
        self.conversation_calls.append({
            "user_id": user_id,
            "other_user_id": other_user_id,
        })
        return {
            "conversation_id": CONVERSATION_ID,
            "created": True,
        }

    def is_conversation_member(self, *, conversation_id, user_id):
        return (conversation_id, user_id) in self.memberships

    def list_conversations(self, *, user_id, limit=50):
        return self.conversations[:limit]

    def create_message(
        self, *, conversation_id, sender_id, body,
        reply_to_message_id=None, forwarded_from_message_id=None
    ):
        result = {
            "message_id": "message-0001",
            "conversation_id": conversation_id,
            "sender_id": sender_id,
            "body": body,
        }
        if reply_to_message_id is not None:
            result["reply_to_message_id"] = reply_to_message_id
        if forwarded_from_message_id is not None:
            result["forwarded_from_message_id"] = forwarded_from_message_id
        self.message_calls.append(result)
        return result

    def get_message_for_forward(self, *, message_id):
        message = self.reference_messages.get(message_id)
        if (
            message is None
            or message.get("deleted_at") is not None
            or message.get("message_type", "text") != "text"
        ):
            return None
        return message

    def get_message_for_reply(self, *, conversation_id, message_id):
        message = self.reference_messages.get(message_id)
        if (
            message is None
            or message.get("conversation_id") != conversation_id
            or message.get("deleted_at") is not None
        ):
            return None
        return message

    def update_message_translation(
        self, *, conversation_id, message_id, translated_text,
        source_language, target_language
    ):
        self.translation_calls.append({
            "conversation_id": conversation_id,
            "message_id": message_id,
            "translated_text": translated_text,
            "source_language": source_language,
            "target_language": target_language,
        })
        return {
            **self.message_calls[-1],
            "translated_text": translated_text,
            "source_language": source_language,
            "target_language": target_language,
        }

    def edit_text_message(
        self, *, user_id, conversation_id, message_id, body
    ):
        self.action_calls.append({
            "action": "edit", "user_id": user_id,
            "conversation_id": conversation_id, "message_id": message_id,
            "body": body,
        })
        return self.edit_result or {
            "message": {
                "message_id": message_id, "conversation_id": conversation_id,
                "sender_id": user_id, "message_type": "text", "body": body,
                "edited_at": "2026-11-27T15:00:00+00:00",
            },
            "previous_translated_text_audio_storage_path": None,
        }

    def hide_message_for_me(self, *, user_id, conversation_id, message_id):
        self.action_calls.append({
            "action": "hide_message_for_me",
            "user_id": user_id,
            "conversation_id": conversation_id,
            "message_id": message_id,
        })
        return True

    def hide_conversation_for_me(self, *, user_id, conversation_id):
        self.action_calls.append({
            "action": "hide_conversation_for_me",
            "user_id": user_id,
            "conversation_id": conversation_id,
        })
        return True

    def delete_message(self, *, user_id, conversation_id, message_id):
        self.action_calls.append({
            "action": "delete", "user_id": user_id,
            "conversation_id": conversation_id, "message_id": message_id,
        })
        return self.delete_result or {
            "message_id": message_id,
            "deleted_at": "2026-11-27T15:01:00+00:00",
            "audio_storage_path": None,
            "translated_audio_storage_path": None,
            "translated_text_audio_storage_path": None,
            "attachment_storage_path": None,
        }

    def add_message_reaction(
        self, *, user_id, conversation_id, message_id, emoji
    ):
        self.action_calls.append({
            "action": "add_reaction", "user_id": user_id,
            "conversation_id": conversation_id, "message_id": message_id,
            "emoji": emoji,
        })
        return self.add_reaction_result

    def remove_message_reaction(
        self, *, user_id, conversation_id, message_id, emoji
    ):
        self.action_calls.append({
            "action": "remove_reaction", "user_id": user_id,
            "conversation_id": conversation_id, "message_id": message_id,
            "emoji": emoji,
        })
        return self.remove_reaction_result

    def mark_conversation_read(self, *, conversation_id, user_id):
        self.read_calls.append({
            "conversation_id": conversation_id,
            "user_id": user_id,
        })
        return self.read_result

    def record_presence(self, *, user_id):
        self.presence_calls.append({"user_id": user_id})

    def set_typing_status(self, **kwargs):
        self.typing_calls.append({"action": "set", **kwargs})

    def is_peer_typing(self, **kwargs):
        self.typing_calls.append({"action": "get", **kwargs})
        return self.typing_result

    def list_incoming_messages(
        self,
        *,
        user_id,
        after_created_at=None,
        after_message_id=None,
        limit=100,
    ):
        self.incoming_calls.append({
            "user_id": user_id,
            "after_created_at": after_created_at,
            "after_message_id": after_message_id,
            "limit": limit,
        })
        return self.incoming_result

    def list_message_updates(self, *, user_id, conversation_id, since):
        self.message_update_calls.append({
            "user_id": user_id,
            "conversation_id": conversation_id,
            "since": since,
        })
        return self.message_updates_result

    def list_messages(self, *, user_id, conversation_id, offset=0, limit=50):
        self.history_calls.append({
            "conversation_id": conversation_id,
            "offset": offset,
            "limit": limit,
        })
        return self.messages[offset:offset + limit]

    def list_message_reply_previews(self, *, user_id, conversation_id, message_ids):
        self.reply_preview_calls = getattr(self, "reply_preview_calls", [])
        self.reply_preview_calls.append({
            "conversation_id": conversation_id,
            "message_ids": message_ids,
        })
        return [
            message for message_id, message in self.reference_messages.items()
            if message_id in message_ids
            and message.get("conversation_id") == conversation_id
            and message.get("deleted_at") is None
        ]


@pytest.fixture
def setup():
    repository = FakeMessagingRepository()
    service = MessagingService(repository)
    return service, repository


def test_search_users_normalizes_prefix_and_returns_public_profiles(setup):
    service, repository = setup

    result = service.search_users(
        current_user_id=USER_ID,
        query="  @OTH  ",
    )

    assert len(result) == 1
    assert result[0] == {
        "nowv_id": OTHER_USER_ID,
        "username": "other_user",
        "display_name": "Other User",
        "preferred_lang": "English",
    }
    assert "email" not in result[0]
    assert repository.search_calls == [{
        "current_user_id": USER_ID,
        "username_prefix": "oth",
        "limit": 20,
    }]


@pytest.mark.parametrize("query", ["", "a", "ab!", "two words", "@"])
def test_search_users_rejects_invalid_prefix(setup, query):
    service, repository = setup

    with pytest.raises(InvalidMessagingInputError):
        service.search_users(
            current_user_id=USER_ID,
            query=query,
        )

    assert repository.search_calls == []


@pytest.mark.parametrize("limit", [0, 21, True, 1.5])
def test_search_users_rejects_invalid_limit(setup, limit):
    service, repository = setup

    with pytest.raises(InvalidMessagingInputError):
        service.search_users(
            current_user_id=USER_ID,
            query="oth",
            limit=limit,
        )

    assert repository.search_calls == []


def test_create_conversation_rejects_unknown_recipient(setup):
    service, repository = setup

    with pytest.raises(RecipientNotFoundError):
        service.create_or_get_direct_conversation(
            current_user_id=USER_ID,
            other_user_id="NOWV-MISSING001",
        )

    assert repository.conversation_calls == []


def test_create_conversation_rejects_self_messaging(setup):
    service, repository = setup

    with pytest.raises(InvalidMessagingInputError):
        service.create_or_get_direct_conversation(
            current_user_id=USER_ID,
            other_user_id=USER_ID.lower(),
        )

    assert repository.conversation_calls == []


def test_create_conversation_uses_verified_current_user(setup):
    service, repository = setup

    result = service.create_or_get_direct_conversation(
        current_user_id=USER_ID,
        other_user_id=OTHER_USER_ID.lower(),
    )

    assert result["conversation_id"] == CONVERSATION_ID
    assert result["created"] is True
    assert result["other_user"]["nowv_id"] == OTHER_USER_ID
    assert "email" not in result["other_user"]
    assert repository.conversation_calls == [{
        "user_id": USER_ID,
        "other_user_id": OTHER_USER_ID,
    }]


def test_create_conversation_rejects_invalid_recipient_id(setup):
    service, repository = setup

    with pytest.raises(InvalidMessagingInputError):
        service.create_or_get_direct_conversation(
            current_user_id=USER_ID,
            other_user_id="not-a-nowv-id",
        )

    assert repository.conversation_calls == []


class FakeTranslationService:
    def __init__(self, result="Translated message", error=None):
        self.result = result
        self.error = error
        self.calls = []

    def translate_text(self, text, source_language, target_language):
        self.calls.append((text, source_language, target_language))
        if self.error is not None:
            raise self.error
        return self.result


def test_send_message_translates_using_sender_and_recipient_preferences(setup):
    _, repository = setup
    repository.users[USER_ID]["preferred_lang"] = "Hausa"
    repository.users[OTHER_USER_ID]["preferred_lang"] = "Mandarin Chinese"
    translator = FakeTranslationService("Sannu")
    service = MessagingService(repository, translation_service=translator)

    result = service.send_message(
        current_user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        body="Hello there",
    )

    assert result["body"] == "Hello there"
    assert "translated_text" not in result
    assert translator.calls == []
    service.translate_text_message_after_save(
        message=result,
        conversation_id=CONVERSATION_ID,
        sender_id=USER_ID,
        source_language=None,
    )
    assert translator.calls == [
        ("Hello there", "Hausa", "Mandarin Chinese")
    ]
    assert repository.message_calls[0]["body"] == "Hello there"
    assert repository.translation_calls == [{
        "conversation_id": CONVERSATION_ID,
        "message_id": "message-0001",
        "translated_text": "Sannu",
        "source_language": "Hausa",
        "target_language": "Mandarin Chinese",
    }]



def test_send_message_respects_explicit_source_language(setup):
    _, repository = setup
    repository.users[USER_ID]["preferred_lang"] = "Hausa"
    repository.users[OTHER_USER_ID]["preferred_lang"] = "French"
    translator = FakeTranslationService("Bonjour")
    service = MessagingService(repository, translation_service=translator)

    message = service.send_message(
        current_user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        body="Good morning",
        source_language="English",
    )
    assert translator.calls == []
    service.translate_text_message_after_save(
        message=message,
        conversation_id=CONVERSATION_ID,
        sender_id=USER_ID,
        source_language="English",
    )
    assert translator.calls == [
        ("Good morning", "English", "French")
    ]



def test_send_message_survives_translation_failure(setup):
    _, repository = setup
    translator = FakeTranslationService(
        error=RuntimeError("provider unavailable")
    )
    service = MessagingService(repository, translation_service=translator)

    result = service.send_message(
        current_user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        body="Original message remains deliverable",
    )

    assert result["body"] == "Original message remains deliverable"
    assert result["message_id"] == "message-0001"
    assert translator.calls == []
    service.translate_text_message_after_save(
        message=result,
        conversation_id=CONVERSATION_ID,
        sender_id=USER_ID,
        source_language=None,
    )
    assert len(repository.message_calls) == 1
    assert repository.translation_calls == []



def test_send_message_trims_body_and_uses_current_session_identity(setup):
    service, repository = setup

    result = service.send_message(
        current_user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        body="  Hello from NowV!  ",
    )

    assert result == {
        "message_id": "message-0001",
        "conversation_id": CONVERSATION_ID,
        "sender_id": USER_ID,
        "body": "Hello from NowV!",
    }
    assert repository.message_calls == [result]


def test_send_message_replies_to_existing_message(setup):
    service, repository = setup
    repository.reference_messages[MESSAGE_ID] = {
        "message_id": MESSAGE_ID,
        "conversation_id": CONVERSATION_ID,
        "body": "Original message",
        "deleted_at": None,
    }

    result = service.send_message(
        current_user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        body="My reply",
        reply_to_message_id=MESSAGE_ID,
    )

    assert result["reply_to_message_id"] == MESSAGE_ID
    assert repository.message_calls[0]["reply_to_message_id"] == MESSAGE_ID


def test_send_message_forwards_accessible_text_message(setup):
    service, repository = setup
    destination_id = "7ce4a2a8-0c01-4d5a-9c93-6a237e4f0123"
    repository.memberships.add((destination_id, USER_ID))
    repository.reference_messages[MESSAGE_ID] = {
        "message_id": MESSAGE_ID,
        "conversation_id": CONVERSATION_ID,
        "body": "Original text to forward",
        "message_type": "text",
        "deleted_at": None,
    }

    result = service.send_message(
        current_user_id=USER_ID,
        conversation_id=destination_id,
        body="Forwarded",
        forwarded_from_message_id=MESSAGE_ID,
    )

    assert result["body"] == "Original text to forward"
    assert result["forwarded_from_message_id"] == MESSAGE_ID
    assert repository.message_calls[0]["forwarded_from_message_id"] == MESSAGE_ID


def test_send_message_rejects_forward_from_inaccessible_conversation(setup):
    service, repository = setup
    destination_id = "7ce4a2a8-0c01-4d5a-9c93-6a237e4f0123"
    repository.memberships.add((destination_id, USER_ID))
    repository.reference_messages[MESSAGE_ID] = {
        "message_id": MESSAGE_ID,
        "conversation_id": "8ce4a2a8-0c01-4d5a-9c93-6a237e4f0123",
        "body": "Private message",
        "message_type": "text",
        "deleted_at": None,
    }

    with pytest.raises(
        InvalidMessagingInputError,
        match="forwarding is unavailable",
    ):
        service.send_message(
            current_user_id=USER_ID,
            conversation_id=destination_id,
            body="Forwarded",
            forwarded_from_message_id=MESSAGE_ID,
        )

    assert repository.message_calls == []


def test_send_message_rejects_forward_into_same_conversation(setup):
    service, repository = setup
    repository.reference_messages[MESSAGE_ID] = {
        "message_id": MESSAGE_ID,
        "conversation_id": CONVERSATION_ID,
        "body": "Original text",
        "message_type": "text",
        "deleted_at": None,
    }

    with pytest.raises(
        InvalidMessagingInputError,
        match="different conversation",
    ):
        service.send_message(
            current_user_id=USER_ID,
            conversation_id=CONVERSATION_ID,
            body="Forwarded",
            forwarded_from_message_id=MESSAGE_ID,
        )

    assert repository.message_calls == []


def test_send_message_rejects_unavailable_reply_source(setup):
    service, repository = setup

    with pytest.raises(
        InvalidMessagingInputError,
        match="replying to is unavailable",
    ):
        service.send_message(
            current_user_id=USER_ID,
            conversation_id=CONVERSATION_ID,
            body="My reply",
            reply_to_message_id=MESSAGE_ID,
        )

    assert repository.message_calls == []


def test_send_message_rejects_invalid_reply_message_id(setup):
    service, repository = setup

    with pytest.raises(InvalidMessagingInputError):
        service.send_message(
            current_user_id=USER_ID,
            conversation_id=CONVERSATION_ID,
            body="My reply",
            reply_to_message_id="not-a-uuid",
        )

    assert repository.message_calls == []


def test_send_message_rejects_non_member(setup):
    service, repository = setup

    with pytest.raises(ConversationNotFoundError):
        service.send_message(
            current_user_id="NOWV-ATTACKER001",
            conversation_id=CONVERSATION_ID,
            body="Unauthorized message",
        )

    assert repository.message_calls == []


@pytest.mark.parametrize(
    "body",
    ["", "   ", "x" * 4001, None, 123],
)
def test_send_message_rejects_invalid_body(setup, body):
    service, repository = setup

    with pytest.raises(InvalidMessagingInputError):
        service.send_message(
            current_user_id=USER_ID,
            conversation_id=CONVERSATION_ID,
            body=body,
        )

    assert repository.message_calls == []


def test_send_message_accepts_4000_characters(setup):
    service, repository = setup
    body = "x" * 4000

    result = service.send_message(
        current_user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        body=body,
    )

    assert result["body"] == body


def test_send_message_rejects_invalid_conversation_id(setup):
    service, repository = setup

    with pytest.raises(InvalidMessagingInputError):
        service.send_message(
            current_user_id=USER_ID,
            conversation_id="not-a-uuid",
            body="Hello",
        )

    assert repository.message_calls == []


def test_list_messages_returns_chronological_order(setup):
    service, repository = setup
    repository.messages = [
        {"message_id": "newest", "body": "Second"},
        {"message_id": "middle", "body": "Middle"},
        {"message_id": "oldest", "body": "First"},
    ]

    result = service.list_messages(
        current_user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        offset=0,
        limit=3,
    )

    assert [message["message_id"] for message in result] == [
        "oldest",
        "middle",
        "newest",
    ]
    assert repository.history_calls == [{
        "conversation_id": CONVERSATION_ID,
        "offset": 0,
        "limit": 3,
    }]


def test_list_message_updates_returns_visible_updates_and_forwards_cursor(setup):
    from datetime import datetime, timezone

    service, repository = setup
    cursor = datetime(2026, 12, 6, 11, 59, tzinfo=timezone.utc)
    repository.message_updates_result["messages"] = [{
        "message_id": MESSAGE_ID,
        "conversation_id": CONVERSATION_ID,
        "sender_id": OTHER_USER_ID,
        "body": "Hello",
        "translated_text": "Sannu",
        "created_at": "2026-12-06T11:00:00+00:00",
        "updated_at": "2026-12-06T11:59:30+00:00",
    }]

    result = service.list_message_updates(
        current_user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        since=cursor,
    )

    assert result["server_time"] == "2026-12-06T12:00:00+00:00"
    assert result["messages"][0]["translated_text"] == "Sannu"
    assert repository.message_update_calls == [{
        "user_id": USER_ID,
        "conversation_id": CONVERSATION_ID,
        "since": cursor,
    }]


def test_list_message_updates_rejects_non_member(setup):
    from datetime import datetime, timezone

    service, repository = setup
    with pytest.raises(ConversationNotFoundError):
        service.list_message_updates(
            current_user_id="NOWV-ATTACKER001",
            conversation_id=CONVERSATION_ID,
            since=datetime(2026, 12, 6, 11, 59, tzinfo=timezone.utc),
        )
    assert repository.message_update_calls == []


@pytest.mark.parametrize(
    "cursor",
    [None, "not-a-date", __import__("datetime").datetime(2026, 12, 6)],
)
def test_list_message_updates_rejects_invalid_cursor(setup, cursor):
    service, repository = setup
    with pytest.raises(InvalidMessagingInputError):
        service.list_message_updates(
            current_user_id=USER_ID,
            conversation_id=CONVERSATION_ID,
            since=cursor,
        )
    assert repository.message_update_calls == []


def test_list_messages_includes_batch_loaded_reply_preview(setup):
    service, repository = setup
    original_id = "44444444-4444-4444-8444-444444444444"
    reply_id = "55555555-5555-4555-8555-555555555555"

    repository.messages = [{
        "message_id": reply_id,
        "conversation_id": CONVERSATION_ID,
        "sender_id": USER_ID,
        "body": "My reply",
        "message_type": "text",
        "reply_to_message_id": original_id,
    }]
    repository.reference_messages[original_id] = {
        "message_id": original_id,
        "conversation_id": CONVERSATION_ID,
        "sender_id": OTHER_USER_ID,
        "body": "Original message",
        "message_type": "text",
    }

    result = service.list_messages(
        current_user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
    )

    assert result[0]["reply_preview"] == {
        "available": True,
        "message_id": original_id,
        "sender_id": OTHER_USER_ID,
        "body": "Original message",
        "message_type": "text",
    }
    assert repository.reply_preview_calls == [{
        "conversation_id": CONVERSATION_ID,
        "message_ids": [original_id],
    }]


def test_list_messages_marks_missing_reply_original_unavailable(setup):
    service, repository = setup
    original_id = "44444444-4444-4444-8444-444444444444"

    repository.messages = [{
        "message_id": "55555555-5555-4555-8555-555555555555",
        "conversation_id": CONVERSATION_ID,
        "sender_id": USER_ID,
        "body": "Reply",
        "message_type": "text",
        "reply_to_message_id": original_id,
    }]

    result = service.list_messages(
        current_user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
    )

    assert result[0]["reply_preview"] == {"available": False}


def test_list_messages_deduplicates_reply_preview_lookup_ids(setup):
    service, repository = setup
    original_id = "44444444-4444-4444-8444-444444444444"

    repository.messages = [
        {
            "message_id": "55555555-5555-4555-8555-555555555555",
            "conversation_id": CONVERSATION_ID,
            "sender_id": USER_ID,
            "body": "Second reply",
            "message_type": "text",
            "reply_to_message_id": original_id,
        },
        {
            "message_id": "66666666-6666-4666-8666-666666666666",
            "conversation_id": CONVERSATION_ID,
            "sender_id": USER_ID,
            "body": "First reply",
            "message_type": "text",
            "reply_to_message_id": original_id,
        },
    ]

    service.list_messages(
        current_user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
    )

    assert len(repository.reply_preview_calls) == 1
    assert repository.reply_preview_calls[0]["message_ids"] == [original_id]


def test_list_messages_skips_reply_lookup_when_page_has_no_replies(setup):
    service, repository = setup
    repository.messages = [{
        "message_id": "55555555-5555-4555-8555-555555555555",
        "conversation_id": CONVERSATION_ID,
        "sender_id": USER_ID,
        "body": "Ordinary message",
        "message_type": "text",
    }]

    service.list_messages(
        current_user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
    )

    assert getattr(repository, "reply_preview_calls", []) == []


def test_list_messages_rejects_non_member(setup):
    service, repository = setup

    with pytest.raises(ConversationNotFoundError):
        service.list_messages(
            current_user_id="NOWV-ATTACKER001",
            conversation_id=CONVERSATION_ID,
        )

    assert repository.history_calls == []


@pytest.mark.parametrize(
    ("offset", "limit"),
    [
        (-1, 50),
        (10001, 50),
        (0, 0),
        (0, 101),
        (True, 50),
        (0, True),
    ],
)
def test_list_messages_rejects_invalid_page(setup, offset, limit):
    service, repository = setup

    with pytest.raises(InvalidMessagingInputError):
        service.list_messages(
            current_user_id=USER_ID,
            conversation_id=CONVERSATION_ID,
            offset=offset,
            limit=limit,
        )

    assert repository.history_calls == []


def test_list_conversations_removes_private_profile_fields(setup):
    service, repository = setup
    repository.conversations = [{
        "conversation_id": CONVERSATION_ID,
        "other_user": profile(),
        "unread_count": 2,
    }]

    result = service.list_conversations(current_user_id=USER_ID)

    assert len(result) == 1
    assert result[0]["other_user"]["nowv_id"] == OTHER_USER_ID
    assert "email" not in result[0]["other_user"]


def test_list_conversations_rejects_invalid_limit(setup):
    service, repository = setup

    with pytest.raises(InvalidMessagingInputError):
        service.list_conversations(
            current_user_id=USER_ID,
            limit=51,
        )

    assert repository.conversations == []


def test_mark_conversation_read_updates_authenticated_member(setup):
    service, repository = setup

    service.mark_conversation_read(
        current_user_id=USER_ID,
        conversation_id=CONVERSATION_ID.upper(),
    )

    assert repository.read_calls == [{
        "conversation_id": CONVERSATION_ID,
        "user_id": USER_ID,
    }]


def test_mark_conversation_read_rejects_non_member(setup):
    service, repository = setup

    with pytest.raises(ConversationNotFoundError):
        service.mark_conversation_read(
            current_user_id="NOWV-ATTACKER001",
            conversation_id=CONVERSATION_ID,
        )

    assert repository.read_calls == []


def test_mark_conversation_read_rejects_invalid_id(setup):
    service, repository = setup

    with pytest.raises(InvalidMessagingInputError):
        service.mark_conversation_read(
            current_user_id=USER_ID,
            conversation_id="not-a-uuid",
        )

    assert repository.read_calls == []


def test_mark_conversation_read_requires_repository_confirmation(setup):
    service, repository = setup
    repository.read_result = False

    with pytest.raises(ConversationNotFoundError):
        service.mark_conversation_read(
            current_user_id=USER_ID,
            conversation_id=CONVERSATION_ID,
        )

    assert len(repository.read_calls) == 1


def test_record_presence_uses_authenticated_user(setup):
    service, repository = setup

    service.record_presence(current_user_id=USER_ID)

    assert repository.presence_calls == [{"user_id": USER_ID}]


def test_set_typing_status_uses_authenticated_conversation_member(setup):
    service, repository = setup

    service.set_typing_status(
        current_user_id=USER_ID,
        conversation_id=CONVERSATION_ID.upper(),
        is_typing=True,
    )

    assert repository.typing_calls == [{
        "action": "set",
        "conversation_id": CONVERSATION_ID,
        "user_id": USER_ID,
        "is_typing": True,
    }]


def test_set_typing_status_rejects_non_member(setup):
    service, repository = setup

    with pytest.raises(ConversationNotFoundError):
        service.set_typing_status(
            current_user_id=OTHER_USER_ID,
            conversation_id=CONVERSATION_ID,
            is_typing=True,
        )

    assert repository.typing_calls == []


def test_get_peer_typing_status_uses_authenticated_member(setup):
    service, repository = setup
    repository.typing_result = True

    result = service.get_peer_typing_status(
        current_user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
    )

    assert result is True
    assert repository.typing_calls == [{
        "action": "get",
        "conversation_id": CONVERSATION_ID,
        "user_id": USER_ID,
    }]


def test_list_incoming_messages_uses_authenticated_user_and_cursor(setup):
    from datetime import datetime, timezone
    from uuid import UUID

    service, repository = setup
    cursor_time = datetime(2026, 11, 25, 14, 0, tzinfo=timezone.utc)
    cursor_id = UUID("11111111-1111-4111-8111-111111111111")

    result = service.list_incoming_messages(
        current_user_id=USER_ID,
        after_created_at=cursor_time,
        after_message_id=cursor_id,
    )

    assert result == repository.incoming_result
    assert repository.incoming_calls == [{
        "user_id": USER_ID,
        "after_created_at": cursor_time,
        "after_message_id": cursor_id,
        "limit": 100,
    }]


def test_list_incoming_messages_establishes_baseline(setup):
    service, repository = setup

    service.list_incoming_messages(current_user_id=USER_ID)

    assert repository.incoming_calls == [{
        "user_id": USER_ID,
        "after_created_at": None,
        "after_message_id": None,
        "limit": 100,
    }]


@pytest.mark.parametrize(
    ("after_created_at", "after_message_id"),
    [
        (None, "11111111-1111-4111-8111-111111111111"),
        ("2026-11-25T14:00:00+00:00", None),
        (datetime(2026, 11, 25, 14, 0), UUID(
            "11111111-1111-4111-8111-111111111111"
        )),
        (datetime(2026, 11, 25, 14, 0, tzinfo=timezone.utc), "invalid"),
    ],
)
def test_list_incoming_messages_rejects_invalid_cursor(
    setup, after_created_at, after_message_id
):
    service, repository = setup

    with pytest.raises(InvalidMessagingInputError):
        service.list_incoming_messages(
            current_user_id=USER_ID,
            after_created_at=after_created_at,
            after_message_id=after_message_id,
        )

    assert repository.incoming_calls == []

class RecordingStorage:
    def __init__(self, *, fail=False):
        self.deleted = []
        self.fail = fail

    def delete(self, storage_path):
        self.deleted.append(storage_path)
        if self.fail:
            from app.services.voice_storage import VoiceStorageError
            raise VoiceStorageError("cleanup failed")


class RecordingAttachmentStorage:
    def __init__(self, *, fail=False):
        self.deleted = []
        self.fail = fail

    def delete(self, storage_path):
        self.deleted.append(storage_path)
        if self.fail:
            from app.services.attachment_storage import AttachmentStorageError
            raise AttachmentStorageError("cleanup failed")


def test_edit_text_message_uses_authenticated_member_and_cleans_old_audio(setup):
    service, repository = setup
    voice_storage = RecordingStorage()
    service.voice_storage = voice_storage
    old_audio = f"{CONVERSATION_ID}/text-audio/old.wav"
    repository.edit_result = {
        "message": {
            "message_id": MESSAGE_ID,
            "conversation_id": CONVERSATION_ID,
            "sender_id": USER_ID,
            "message_type": "text",
            "body": "Updated text",
            "edited_at": "2026-11-27T15:00:00+00:00",
        },
        "previous_translated_text_audio_storage_path": old_audio,
    }

    result = service.edit_text_message(
        current_user_id=USER_ID,
        conversation_id=CONVERSATION_ID.upper(),
        message_id=MESSAGE_ID.upper(),
        body="  Updated text  ",
    )

    assert result["body"] == "Updated text"
    assert repository.action_calls == [{
        "action": "edit", "user_id": USER_ID,
        "conversation_id": CONVERSATION_ID, "message_id": MESSAGE_ID,
        "body": "Updated text",
    }]
    assert voice_storage.deleted == [old_audio]


def test_edit_text_message_rejects_non_member(setup):
    service, repository = setup
    with pytest.raises(ConversationNotFoundError):
        service.edit_text_message(
            current_user_id="NOWV-ATTACKER001",
            conversation_id=CONVERSATION_ID,
            message_id=MESSAGE_ID,
            body="Changed",
        )
    assert repository.action_calls == []


@pytest.mark.parametrize("body", [None, "", "   ", "x" * 4001])
def test_edit_text_message_rejects_invalid_body(setup, body):
    service, repository = setup
    with pytest.raises(InvalidMessagingInputError):
        service.edit_text_message(
            current_user_id=USER_ID,
            conversation_id=CONVERSATION_ID,
            message_id=MESSAGE_ID,
            body=body,
        )
    assert repository.action_calls == []


def test_edit_text_message_rejects_invalid_message_id(setup):
    service, repository = setup
    with pytest.raises(InvalidMessagingInputError):
        service.edit_text_message(
            current_user_id=USER_ID,
            conversation_id=CONVERSATION_ID,
            message_id="not-a-uuid",
            body="Changed",
        )
    assert repository.action_calls == []


def test_delete_message_cleans_private_files_and_hides_storage_paths(setup):
    service, repository = setup
    voice_storage = RecordingStorage()
    attachment_storage = RecordingAttachmentStorage()
    service.voice_storage = voice_storage
    service.attachment_storage = attachment_storage
    repository.delete_result = {
        "message_id": MESSAGE_ID,
        "deleted_at": "2026-11-27T15:01:00+00:00",
        "audio_storage_path": f"{CONVERSATION_ID}/voice/original.webm",
        "translated_audio_storage_path": f"{CONVERSATION_ID}/voice/translated.wav",
        "translated_text_audio_storage_path": f"{CONVERSATION_ID}/voice/text.wav",
        "attachment_storage_path": f"{CONVERSATION_ID}/attachments/photo.jpg",
    }

    result = service.delete_message(
        current_user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        message_id=MESSAGE_ID,
    )

    assert result == {
        "message_id": MESSAGE_ID,
        "deleted_at": "2026-11-27T15:01:00+00:00",
    }
    assert len(voice_storage.deleted) == 3
    assert set(voice_storage.deleted) == {
        f"{CONVERSATION_ID}/voice/original.webm",
        f"{CONVERSATION_ID}/voice/translated.wav",
        f"{CONVERSATION_ID}/voice/text.wav",
    }
    assert attachment_storage.deleted == [
        f"{CONVERSATION_ID}/attachments/photo.jpg"
    ]


def test_delete_message_rejects_non_member(setup):
    service, repository = setup
    with pytest.raises(ConversationNotFoundError):
        service.delete_message(
            current_user_id="NOWV-ATTACKER001",
            conversation_id=CONVERSATION_ID,
            message_id=MESSAGE_ID,
        )
    assert repository.action_calls == []


def test_delete_message_succeeds_when_storage_cleanup_fails(setup):
    service, repository = setup
    voice_storage = RecordingStorage(fail=True)
    attachment_storage = RecordingAttachmentStorage(fail=True)
    service.voice_storage = voice_storage
    service.attachment_storage = attachment_storage
    repository.delete_result = {
        "message_id": MESSAGE_ID,
        "deleted_at": "2026-11-27T15:01:00+00:00",
        "audio_storage_path": f"{CONVERSATION_ID}/voice/original.webm",
        "translated_audio_storage_path": None,
        "translated_text_audio_storage_path": None,
        "attachment_storage_path": f"{CONVERSATION_ID}/attachments/photo.jpg",
    }

    result = service.delete_message(
        current_user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        message_id=MESSAGE_ID,
    )

    assert result["message_id"] == MESSAGE_ID
    assert len(voice_storage.deleted) == 1
    assert len(attachment_storage.deleted) == 1


def test_add_message_reaction_uses_authenticated_member(setup):
    service, repository = setup
    expected = {
        "reaction_id": "11111111-1111-4111-8111-111111111111",
        "conversation_id": CONVERSATION_ID,
        "message_id": MESSAGE_ID,
        "user_id": USER_ID,
        "emoji": "👍",
        "created_at": "2026-11-27T15:02:00+00:00",
    }
    repository.add_reaction_result = expected

    result = service.add_message_reaction(
        current_user_id=USER_ID,
        conversation_id=CONVERSATION_ID.upper(),
        message_id=MESSAGE_ID.upper(),
        emoji="👍",
    )

    assert result == expected
    assert repository.action_calls == [{
        "action": "add_reaction", "user_id": USER_ID,
        "conversation_id": CONVERSATION_ID, "message_id": MESSAGE_ID,
        "emoji": "👍",
    }]


@pytest.mark.parametrize("emoji", [None, "", "  👍", "👍  ", "x" * 17])
def test_add_message_reaction_rejects_invalid_emoji(setup, emoji):
    service, repository = setup
    with pytest.raises(InvalidMessagingInputError):
        service.add_message_reaction(
            current_user_id=USER_ID,
            conversation_id=CONVERSATION_ID,
            message_id=MESSAGE_ID,
            emoji=emoji,
        )
    assert repository.action_calls == []


def test_add_message_reaction_rejects_non_member(setup):
    service, repository = setup
    with pytest.raises(ConversationNotFoundError):
        service.add_message_reaction(
            current_user_id="NOWV-ATTACKER001",
            conversation_id=CONVERSATION_ID,
            message_id=MESSAGE_ID,
            emoji="👍",
        )
    assert repository.action_calls == []


def test_remove_message_reaction_uses_authenticated_member(setup):
    service, repository = setup
    repository.remove_reaction_result = True

    result = service.remove_message_reaction(
        current_user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        message_id=MESSAGE_ID,
        emoji="❤️",
    )

    assert result is True
    assert repository.action_calls == [{
        "action": "remove_reaction", "user_id": USER_ID,
        "conversation_id": CONVERSATION_ID, "message_id": MESSAGE_ID,
        "emoji": "❤️",
    }]


def test_remove_message_reaction_rejects_non_member(setup):
    service, repository = setup
    with pytest.raises(ConversationNotFoundError):
        service.remove_message_reaction(
            current_user_id="NOWV-ATTACKER001",
            conversation_id=CONVERSATION_ID,
            message_id=MESSAGE_ID,
            emoji="👍",
        )
    assert repository.action_calls == []


def test_list_messages_keeps_deleted_entry_but_hides_its_content(setup):
    service, repository = setup
    deleted_at = "2026-11-27T15:30:00+00:00"
    repository.messages = [
        {
            "message_id": "22222222-2222-4222-8222-222222222222",
            "conversation_id": CONVERSATION_ID,
            "sender_id": OTHER_USER_ID,
            "body": "Newest visible message",
            "created_at": "2026-11-27T15:20:00+00:00",
            "message_type": "text",
        },
        {
            "message_id": MESSAGE_ID,
            "conversation_id": CONVERSATION_ID,
            "sender_id": USER_ID,
            "body": "SECRET DELETED BODY",
            "created_at": "2026-11-27T15:10:00+00:00",
            "message_type": "attachment",
            "deleted_at": deleted_at,
            "translated_text": "SECRET TRANSLATION",
            "transcription": "SECRET TRANSCRIPTION",
            "attachment_filename": "private.pdf",
            "attachment_size_bytes": 456,
        },
        {
            "message_id": "33333333-3333-4333-8333-333333333333",
            "conversation_id": CONVERSATION_ID,
            "sender_id": OTHER_USER_ID,
            "body": "Oldest visible message",
            "created_at": "2026-11-27T15:00:00+00:00",
            "message_type": "text",
        },
    ]

    result = service.list_messages(
        current_user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        limit=3,
    )

    assert [item["message_id"] for item in result] == [
        "33333333-3333-4333-8333-333333333333",
        MESSAGE_ID,
        "22222222-2222-4222-8222-222222222222",
    ]
    deleted = result[1]
    assert deleted == {
        "message_id": MESSAGE_ID,
        "conversation_id": CONVERSATION_ID,
        "sender_id": USER_ID,
        "body": "This message was deleted",
        "created_at": "2026-11-27T15:10:00+00:00",
        "message_type": "text",
        "deleted_at": deleted_at,
    }
    assert "SECRET DELETED BODY" not in repr(result)
    assert "SECRET TRANSLATION" not in repr(result)
    assert "private.pdf" not in repr(result)


def test_edit_text_message_maps_repository_missing_to_not_found(setup):
    service, repository = setup

    def fail(**kwargs):
        raise RepositoryRecordNotFoundError("not found")

    repository.edit_text_message = fail
    with pytest.raises(ConversationNotFoundError):
        service.edit_text_message(
            current_user_id=USER_ID,
            conversation_id=CONVERSATION_ID,
            message_id=MESSAGE_ID,
            body="Updated body",
        )


def test_delete_message_maps_repository_invalid_input(setup):
    service, repository = setup

    def fail(**kwargs):
        raise RepositoryInvalidInputError("invalid")

    repository.delete_message = fail
    with pytest.raises(InvalidMessagingInputError):
        service.delete_message(
            current_user_id=USER_ID,
            conversation_id=CONVERSATION_ID,
            message_id=MESSAGE_ID,
        )


@pytest.mark.parametrize(
    ("message_type", "deleted_at"),
    [
        ("image", None),
        ("text", "2026-11-27T15:00:00+00:00"),
    ],
)
def test_send_message_rejects_deleted_or_non_text_forward_sources(
    setup, message_type, deleted_at
):
    service, repository = setup
    destination_id = "7ce4a2a8-0c01-4d5a-9c93-6a237e4f0123"
    repository.memberships.add((destination_id, USER_ID))
    repository.reference_messages[MESSAGE_ID] = {
        "message_id": MESSAGE_ID,
        "conversation_id": CONVERSATION_ID,
        "body": "Unavailable source",
        "message_type": message_type,
        "deleted_at": deleted_at,
    }

    with pytest.raises(
        InvalidMessagingInputError,
        match="forwarding is unavailable",
    ):
        service.send_message(
            current_user_id=USER_ID,
            conversation_id=destination_id,
            body="Forwarded",
            forwarded_from_message_id=MESSAGE_ID,
        )

    assert repository.message_calls == []


def test_send_message_rejects_message_as_both_reply_and_forward(setup):
    service, repository = setup
    destination_id = "7ce4a2a8-0c01-4d5a-9c93-6a237e4f0123"
    repository.memberships.add((destination_id, USER_ID))
    repository.reference_messages[MESSAGE_ID] = {
        "message_id": MESSAGE_ID,
        "conversation_id": CONVERSATION_ID,
        "body": "Original text",
        "message_type": "text",
        "deleted_at": None,
    }

    with pytest.raises(
        InvalidMessagingInputError,
        match="both a reply and a forward",
    ):
        service.send_message(
            current_user_id=USER_ID,
            conversation_id=destination_id,
            body="Forwarded",
            reply_to_message_id=MESSAGE_ID,
            forwarded_from_message_id=MESSAGE_ID,
        )

    assert repository.message_calls == []
