from datetime import datetime, timezone
from uuid import UUID

import pytest

from app.services.messaging import (
    ConversationNotFoundError,
    InvalidMessagingInputError,
    MessagingService,
    RecipientNotFoundError,
)


USER_ID = "NOWV-API1234"
OTHER_USER_ID = "NOWV-OTHER001"
CONVERSATION_ID = "5ce4a2a8-0c01-4d5a-9c93-6a237e4f0123"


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
        self.conversations = []
        self.messages = []
        self.created_message = None
        self.read_calls = []
        self.presence_calls = []
        self.read_result = True
        self.incoming_calls = []
        self.incoming_result = {
            "server_time": "2026-11-25T14:00:00+00:00",
            "messages": [],
        }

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

    def create_message(self, *, conversation_id, sender_id, body):
        result = {
            "message_id": "message-0001",
            "conversation_id": conversation_id,
            "sender_id": sender_id,
            "body": body,
        }
        self.message_calls.append(result)
        return result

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

    def mark_conversation_read(self, *, conversation_id, user_id):
        self.read_calls.append({
            "conversation_id": conversation_id,
            "user_id": user_id,
        })
        return self.read_result

    def record_presence(self, *, user_id):
        self.presence_calls.append({"user_id": user_id})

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

    def list_messages(self, *, conversation_id, offset=0, limit=50):
        self.history_calls.append({
            "conversation_id": conversation_id,
            "offset": offset,
            "limit": limit,
        })
        return self.messages[offset:offset + limit]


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

    assert translator.calls == [(
        "Hello there", "Hausa", "Mandarin Chinese"
    )]
    assert result["body"] == "Hello there"
    assert result["translated_text"] == "Sannu"
    assert result["source_language"] == "Hausa"
    assert result["target_language"] == "Mandarin Chinese"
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

    service.send_message(
        current_user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        body="Good morning",
        source_language="English",
    )

    assert translator.calls == [(
        "Good morning", "English", "French"
    )]


def test_send_message_survives_translation_failure(setup):
    _, repository = setup
    translator = FakeTranslationService(error=RuntimeError("provider unavailable"))
    service = MessagingService(repository, translation_service=translator)

    result = service.send_message(
        current_user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        body="Original message remains deliverable",
    )

    assert result["body"] == "Original message remains deliverable"
    assert result["message_id"] == "message-0001"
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
