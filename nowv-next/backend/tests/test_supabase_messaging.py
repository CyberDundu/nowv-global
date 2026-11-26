from types import SimpleNamespace

import pytest

from app.repositories.supabase_messaging import (
    SupabaseMessagingRepository,
)


CONVERSATION_ID = "5ce4a2a8-0c01-4d5a-9c93-6a237e4f0123"
MESSAGE_ID = "1b753c1f-42a0-4b5c-9e1b-2a1e4c7d8901"
USER_ID = "NOWV-API1234"
OTHER_USER_ID = "NOWV-OTHER001"


class FakeQuery:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def _record(self, method, *args, **kwargs):
        self.calls.append((method, args, kwargs))
        return self

    def select(self, *args, **kwargs):
        return self._record("select", *args, **kwargs)

    def ilike(self, *args, **kwargs):
        return self._record("ilike", *args, **kwargs)

    def neq(self, *args, **kwargs):
        return self._record("neq", *args, **kwargs)

    def eq(self, *args, **kwargs):
        return self._record("eq", *args, **kwargs)

    def order(self, *args, **kwargs):
        return self._record("order", *args, **kwargs)

    def limit(self, *args, **kwargs):
        return self._record("limit", *args, **kwargs)

    def in_(self, *args, **kwargs):
        return self._record("in_", *args, **kwargs)

    def range(self, *args, **kwargs):
        return self._record("range", *args, **kwargs)

    def insert(self, *args, **kwargs):
        return self._record("insert", *args, **kwargs)

    def update(self, *args, **kwargs):
        return self._record("update", *args, **kwargs)

    def execute(self):
        self.calls.append(("execute", (), {}))
        return self.response


class FakeSupabaseClient:
    def __init__(self):
        self.table_responses = {}
        self.rpc_responses = {}
        self.table_calls = []
        self.rpc_calls = []

    @staticmethod
    def _response(value):
        if hasattr(value, "data"):
            return value
        return SimpleNamespace(data=value)

    def table(self, table_name):
        queue = self.table_responses.get(table_name, [])
        value = queue.pop(0) if queue else []
        query = FakeQuery(self._response(value))
        self.table_calls.append((table_name, query))
        return query

    def rpc(self, function_name, params):
        self.rpc_calls.append((function_name, params))
        value = self.rpc_responses.get(function_name, [])
        return FakeQuery(self._response(value))


def make_repository():
    client = FakeSupabaseClient()
    return SupabaseMessagingRepository(client), client


def methods(query, name):
    return [call for call in query.calls if call[0] == name]


def test_search_users_filters_prefix_and_excludes_current_user():
    repository, client = make_repository()
    client.table_responses["nowv_users"] = [[
        {
            "nowv_id": OTHER_USER_ID,
            "username": "other_user",
            "display_name": "Other User",
            "preferred_lang": "English",
        }
    ]]

    result = repository.search_users(
        current_user_id=USER_ID,
        username_prefix="oth",
        limit=10,
    )

    assert len(result) == 1
    assert result[0]["nowv_id"] == OTHER_USER_ID

    table_name, query = client.table_calls[0]
    assert table_name == "nowv_users"
    assert methods(query, "select")[0][1] == (
        repository.USER_FIELDS,
    )
    assert methods(query, "ilike")[0][1] == (
        "username",
        "oth%",
    )
    assert methods(query, "neq")[0][1] == (
        "nowv_id",
        USER_ID,
    )
    assert methods(query, "limit")[0][1] == (10,)


def test_create_or_get_direct_conversation_calls_rpc():
    repository, client = make_repository()
    client.rpc_responses[
        "nowv_get_or_create_direct_conversation"
    ] = [{
        "conversation_id": CONVERSATION_ID,
        "created": True,
    }]

    result = repository.create_or_get_direct_conversation(
        user_id=USER_ID,
        other_user_id=OTHER_USER_ID,
    )

    assert result == {
        "conversation_id": CONVERSATION_ID,
        "created": True,
    }
    assert client.rpc_calls == [(
        "nowv_get_or_create_direct_conversation",
        {
            "p_user_id": USER_ID,
            "p_other_user_id": OTHER_USER_ID,
        },
    )]


def test_create_or_get_rejects_self_conversation():
    repository, client = make_repository()

    with pytest.raises(ValueError):
        repository.create_or_get_direct_conversation(
            user_id=USER_ID,
            other_user_id=USER_ID,
        )

    assert client.rpc_calls == []


def test_create_or_get_rejects_invalid_rpc_response():
    repository, client = make_repository()
    client.rpc_responses[
        "nowv_get_or_create_direct_conversation"
    ] = [{
        "conversation_id": "not-a-uuid",
        "created": True,
    }]

    with pytest.raises(RuntimeError):
        repository.create_or_get_direct_conversation(
            user_id=USER_ID,
            other_user_id=OTHER_USER_ID,
        )


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        ([{"user_id": USER_ID}], True),
        ([], False),
    ],
)
def test_membership_check(rows, expected):
    repository, client = make_repository()
    client.table_responses[
        "nowv_conversation_participants"
    ] = [rows]

    result = repository.is_conversation_member(
        conversation_id=CONVERSATION_ID,
        user_id=USER_ID,
    )

    assert result is expected
    table_name, query = client.table_calls[0]
    assert table_name == "nowv_conversation_participants"
    assert methods(query, "eq") == [
        ("eq", ("conversation_id", CONVERSATION_ID), {}),
        ("eq", ("user_id", USER_ID), {}),
    ]


def test_get_conversation_returns_record():
    repository, client = make_repository()
    expected = {
        "conversation_id": CONVERSATION_ID,
        "direct_user_low": USER_ID,
        "direct_user_high": OTHER_USER_ID,
    }
    client.table_responses["nowv_conversations"] = [[expected]]

    result = repository.get_conversation(CONVERSATION_ID)

    assert result == expected


def test_get_conversation_returns_none_when_missing():
    repository, client = make_repository()
    client.table_responses["nowv_conversations"] = [[]]

    assert repository.get_conversation(CONVERSATION_ID) is None


def test_list_conversations_returns_other_participant_profile():
    repository, client = make_repository()

    client.table_responses["nowv_conversation_participants"] = [[
        {
            "conversation_id": CONVERSATION_ID,
            "joined_at": "2026-11-25T01:00:00+00:00",
        }
    ]]
    client.rpc_responses["nowv_get_conversation_status"] = [
        {
            "conversation_id": CONVERSATION_ID,
            "other_user_id": OTHER_USER_ID,
            "unread_count": 2,
            "is_online": True,
        }
    ]
    client.table_responses["nowv_conversations"] = [[
        {
            "conversation_id": CONVERSATION_ID,
            "direct_user_low": USER_ID,
            "direct_user_high": OTHER_USER_ID,
            "created_at": "2026-11-25T01:00:00+00:00",
            "updated_at": "2026-11-25T01:00:00+00:00",
        }
    ]]
    client.table_responses["nowv_users"] = [[
        {
            "nowv_id": OTHER_USER_ID,
            "username": "other_user",
            "display_name": "Other User",
            "preferred_lang": "English",
        }
    ]]

    result = repository.list_conversations(user_id=USER_ID)

    assert len(result) == 1
    assert result[0]["conversation_id"] == CONVERSATION_ID
    assert result[0]["other_user"]["nowv_id"] == OTHER_USER_ID
    assert result[0]["unread_count"] == 2
    assert result[0]["other_user"]["is_online"] is True
    assert client.rpc_calls == [(
        "nowv_get_conversation_status",
        {"p_user_id": USER_ID},
    )]


def test_list_conversations_returns_empty_without_memberships():
    repository, client = make_repository()
    client.table_responses[
        "nowv_conversation_participants"
    ] = [[]]

    assert repository.list_conversations(user_id=USER_ID) == []
    assert len(client.table_calls) == 1


def test_create_message_inserts_supplied_server_sender():
    repository, client = make_repository()
    client.table_responses["nowv_messages"] = [[
        {
            "message_id": MESSAGE_ID,
            "conversation_id": CONVERSATION_ID,
            "sender_id": USER_ID,
            "body": "Hello",
            "created_at": "2026-11-25T01:00:00+00:00",
        }
    ]]

    result = repository.create_message(
        conversation_id=CONVERSATION_ID,
        sender_id=USER_ID,
        body="Hello",
    )

    assert result["message_id"] == MESSAGE_ID
    assert result["sender_id"] == USER_ID

    table_name, query = client.table_calls[0]
    assert table_name == "nowv_messages"
    assert methods(query, "insert")[0][1] == ({
        "conversation_id": CONVERSATION_ID,
        "sender_id": USER_ID,
        "body": "Hello",
    },)


def test_create_message_rejects_missing_database_confirmation():
    repository, client = make_repository()
    client.table_responses["nowv_messages"] = [[]]

    with pytest.raises(RuntimeError):
        repository.create_message(
            conversation_id=CONVERSATION_ID,
            sender_id=USER_ID,
            body="Hello",
        )


def test_list_messages_uses_descending_order_and_requested_page():
    repository, client = make_repository()
    client.table_responses["nowv_messages"] = [[
        {
            "message_id": MESSAGE_ID,
            "conversation_id": CONVERSATION_ID,
            "sender_id": USER_ID,
            "body": "Hello",
            "created_at": "2026-11-25T01:00:00+00:00",
        }
    ]]

    result = repository.list_messages(
        conversation_id=CONVERSATION_ID,
        offset=20,
        limit=10,
    )

    assert len(result) == 1
    _, query = client.table_calls[0]
    assert methods(query, "order") == [
        ("order", ("created_at",), {"desc": True}),
        ("order", ("message_id",), {"desc": True}),
    ]
    assert methods(query, "range")[0][1] == (20, 29)


def test_repository_rejects_response_without_data():
    repository, client = make_repository()
    client.table_responses["nowv_users"] = [
        SimpleNamespace()
    ]

    with pytest.raises(RuntimeError):
        repository.search_users(
            current_user_id=USER_ID,
            username_prefix="oth",
        )


def test_get_user_profile_returns_public_fields():
    repository, client = make_repository()
    expected = {
        "nowv_id": OTHER_USER_ID,
        "username": "other_user",
        "display_name": "Other User",
        "preferred_lang": "English",
    }
    client.table_responses["nowv_users"] = [[expected]]

    assert repository.get_user_profile(OTHER_USER_ID) == expected

    table_name, query = client.table_calls[0]
    assert table_name == "nowv_users"
    assert methods(query, "eq")[0][1] == ("nowv_id", OTHER_USER_ID)


def test_get_user_profile_returns_none_for_unknown_user():
    repository, client = make_repository()
    client.table_responses["nowv_users"] = [[]]

    assert repository.get_user_profile(OTHER_USER_ID) is None


def test_mark_conversation_read_calls_rpc_with_authenticated_identity():
    repository, client = make_repository()
    client.rpc_responses["nowv_mark_conversation_read"] = True

    result = repository.mark_conversation_read(
        conversation_id=CONVERSATION_ID,
        user_id=USER_ID,
    )

    assert result is True
    assert client.rpc_calls == [(
        "nowv_mark_conversation_read",
        {
            "p_user_id": USER_ID,
            "p_conversation_id": CONVERSATION_ID,
        },
    )]


def test_mark_conversation_read_returns_false_when_not_confirmed():
    repository, client = make_repository()
    client.rpc_responses["nowv_mark_conversation_read"] = False

    assert repository.mark_conversation_read(
        conversation_id=CONVERSATION_ID,
        user_id=USER_ID,
    ) is False


@pytest.mark.parametrize("response", [None, [], 1, "true"])
def test_mark_conversation_read_rejects_malformed_rpc_response(response):
    repository, client = make_repository()
    client.rpc_responses["nowv_mark_conversation_read"] = response

    with pytest.raises(RuntimeError, match="invalid read-marker result"):
        repository.mark_conversation_read(
            conversation_id=CONVERSATION_ID,
            user_id=USER_ID,
        )


def test_record_presence_calls_rpc_with_authenticated_identity():
    repository, client = make_repository()
    client.rpc_responses["nowv_record_presence"] = None

    assert repository.record_presence(user_id=USER_ID) is None
    assert client.rpc_calls == [(
        "nowv_record_presence",
        {"p_user_id": USER_ID},
    )]


def test_list_incoming_messages_establishes_initial_baseline():
    repository, client = make_repository()
    client.rpc_responses["nowv_get_incoming_messages"] = {
        "server_time": "2026-11-25T14:00:00+00:00",
        "messages": [],
    }

    result = repository.list_incoming_messages(user_id=USER_ID)

    assert result == {
        "server_time": "2026-11-25T14:00:00+00:00",
        "messages": [],
    }
    assert client.rpc_calls == [(
        "nowv_get_incoming_messages",
        {
            "p_user_id": USER_ID,
            "p_after_created_at": None,
            "p_after_message_id": None,
            "p_limit": 100,
        },
    )]


def test_list_incoming_messages_forwards_cursor_and_validates_message():
    from datetime import datetime, timezone
    from uuid import UUID

    repository, client = make_repository()
    created_at = "2026-11-25T14:01:00+00:00"
    client.rpc_responses["nowv_get_incoming_messages"] = {
        "server_time": "2026-11-25T14:02:00+00:00",
        "messages": [{
            "message_id": MESSAGE_ID,
            "conversation_id": CONVERSATION_ID,
            "sender_id": OTHER_USER_ID,
            "sender_display_name": "Other User",
            "body": "Hello",
            "created_at": created_at,
        }],
    }

    result = repository.list_incoming_messages(
        user_id=USER_ID,
        after_created_at=datetime(2026, 11, 25, 14, 0, tzinfo=timezone.utc),
        after_message_id=UUID(MESSAGE_ID),
    )

    assert result["messages"][0] == {
        "message_id": MESSAGE_ID,
        "conversation_id": CONVERSATION_ID,
        "sender_id": OTHER_USER_ID,
        "sender_display_name": "Other User",
        "body": "Hello",
        "created_at": created_at,
    }
    assert client.rpc_calls[0] == (
        "nowv_get_incoming_messages",
        {
            "p_user_id": USER_ID,
            "p_after_created_at": "2026-11-25T14:00:00+00:00",
            "p_after_message_id": MESSAGE_ID,
            "p_limit": 100,
        },
    )


def test_list_incoming_messages_rejects_incomplete_cursor():
    from datetime import datetime, timezone

    repository, client = make_repository()

    with pytest.raises(ValueError, match="Both message cursor"):
        repository.list_incoming_messages(
            user_id=USER_ID,
            after_created_at=datetime(
                2026, 11, 25, 14, 0, tzinfo=timezone.utc
            ),
        )

    assert client.rpc_calls == []


@pytest.mark.parametrize(
    "response",
    [
        None,
        [],
        {},
        {"server_time": "invalid", "messages": []},
        {"server_time": "2026-11-25T14:00:00", "messages": []},
        {"server_time": "2026-11-25T14:00:00+00:00", "messages": None},
        {
            "server_time": "2026-11-25T14:00:00+00:00",
            "messages": [{"message_id": "invalid"}],
        },
    ],
)
def test_list_incoming_messages_rejects_malformed_rpc_response(response):
    repository, client = make_repository()
    client.rpc_responses["nowv_get_incoming_messages"] = response

    with pytest.raises(RuntimeError):
        repository.list_incoming_messages(user_id=USER_ID)


def test_create_attachment_message_persists_public_metadata_only():
    repository, client = make_repository()
    client.table_responses["nowv_messages"] = [[{
        "message_id": MESSAGE_ID,
        "conversation_id": CONVERSATION_ID,
        "sender_id": USER_ID,
        "body": "Attachment",
        "message_type": "attachment",
        "attachment_mime_type": "image/jpeg",
        "attachment_filename": "photo.jpg",
        "attachment_size_bytes": 1234,
        "attachment_kind": "photo",
        "attachment_caption": "Sample photo",
    }]]

    result = repository.create_attachment_message(
        conversation_id=CONVERSATION_ID,
        sender_id=USER_ID,
        storage_path=f"{CONVERSATION_ID}/attachments/photo.jpg",
        mime_type="image/jpeg",
        filename="photo.jpg",
        size_bytes=1234,
        kind="photo",
        caption="Sample photo",
    )

    assert result["message_id"] == MESSAGE_ID
    assert result["attachment_filename"] == "photo.jpg"
    _, query = client.table_calls[0]
    inserted = methods(query, "insert")[0][1][0]
    assert inserted["attachment_storage_path"].endswith("photo.jpg")
    selected = methods(query, "select")[0][1][0]
    assert "attachment_storage_path" not in selected


@pytest.mark.parametrize(
    ("storage_path", "mime_type", "filename", "size_bytes", "kind"),
    [
        ("../private/photo.jpg", "image/jpeg", "photo.jpg", 100, "photo"),
        (f"{CONVERSATION_ID}/photo.jpg", "image/png", "photo.jpg", 100, "photo"),
        (f"{CONVERSATION_ID}/photo.jpg", "image/jpeg", "../photo.jpg", 100, "photo"),
        (f"{CONVERSATION_ID}/photo.jpg", "image/jpeg", "photo.jpg", 0, "photo"),
        (f"{CONVERSATION_ID}/photo.jpg", "image/jpeg", "photo.jpg", 100, "video"),
    ],
)
def test_create_attachment_message_rejects_invalid_metadata(
    storage_path, mime_type, filename, size_bytes, kind
):
    repository, client = make_repository()
    with pytest.raises(ValueError):
        repository.create_attachment_message(
            conversation_id=CONVERSATION_ID,
            sender_id=USER_ID,
            storage_path=storage_path,
            mime_type=mime_type,
            filename=filename,
            size_bytes=size_bytes,
            kind=kind,
        )
    assert client.table_calls == []


def test_update_attachment_translation_filters_attachment_type():
    repository, client = make_repository()
    client.table_responses["nowv_messages"] = [[{
        "message_id": MESSAGE_ID,
        "conversation_id": CONVERSATION_ID,
        "translated_text": "Bonjour",
    }]]

    result = repository.update_attachment_message_translation(
        conversation_id=CONVERSATION_ID,
        message_id=MESSAGE_ID,
        translated_text="Bonjour",
        source_language="en",
        target_language="fr",
        transcription="Hello there",
        transcription_language="en",
    )

    assert result["translated_text"] == "Bonjour"
    _, query = client.table_calls[0]
    values = methods(query, "update")[0][1][0]
    assert values == {
        "translated_text": "Bonjour",
        "source_language": "en",
        "target_language": "fr",
        "transcription": "Hello there",
        "transcription_language": "en",
    }
    assert methods(query, "eq")[-1][1] == ("message_type", "attachment")


def test_update_attachment_caption_translation_preserves_transcription():
    repository, client = make_repository()
    client.table_responses["nowv_messages"] = [[{
        "message_id": MESSAGE_ID,
        "conversation_id": CONVERSATION_ID,
        "translated_text": "Une légende",
    }]]

    repository.update_attachment_message_translation(
        conversation_id=CONVERSATION_ID,
        message_id=MESSAGE_ID,
        translated_text="Une légende",
        source_language="en",
        target_language="fr",
    )

    _, query = client.table_calls[0]
    values = methods(query, "update")[0][1][0]
    assert "transcription" not in values
    assert "transcription_language" not in values


def test_get_attachment_message_fetches_private_metadata():
    repository, client = make_repository()
    client.table_responses["nowv_messages"] = [[{
        "message_id": MESSAGE_ID,
        "conversation_id": CONVERSATION_ID,
        "attachment_storage_path": f"{CONVERSATION_ID}/attachments/photo.jpg",
        "attachment_mime_type": "image/jpeg",
        "attachment_filename": "photo.jpg",
        "attachment_size_bytes": 1234,
        "attachment_kind": "photo",
        "message_type": "attachment",
    }]]

    result = repository.get_attachment_message(
        conversation_id=CONVERSATION_ID,
        message_id=MESSAGE_ID,
    )

    assert result["attachment_storage_path"].endswith("photo.jpg")
    _, query = client.table_calls[0]
    assert methods(query, "select")[0][1] == (
        repository.PRIVATE_ATTACHMENT_FIELDS,
    )


def test_get_attachment_message_rejects_unsafe_storage_path():
    repository, client = make_repository()
    client.table_responses["nowv_messages"] = [[{
        "message_id": MESSAGE_ID,
        "conversation_id": CONVERSATION_ID,
        "attachment_storage_path": f"{CONVERSATION_ID}/../secret.jpg",
        "attachment_mime_type": "image/jpeg",
        "attachment_filename": "photo.jpg",
        "attachment_size_bytes": 1234,
        "attachment_kind": "photo",
        "message_type": "attachment",
    }]]

    with pytest.raises(RuntimeError, match="invalid attachment storage metadata"):
        repository.get_attachment_message(
            conversation_id=CONVERSATION_ID,
            message_id=MESSAGE_ID,
        )
