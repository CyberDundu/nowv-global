from types import SimpleNamespace

import pytest

from postgrest.exceptions import APIError

from app.repositories.messaging_errors import (
    RepositoryInvalidInputError,
    RepositoryRecordNotFoundError,
)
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

    def is_(self, *args, **kwargs):
        return self._record("is_", *args, **kwargs)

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
    client.rpc_responses["nowv_get_hidden_conversation_ids"] = []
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
    assert client.rpc_calls == [
        (
            "nowv_get_hidden_conversation_ids",
            {"p_user_id": USER_ID},
        ),
        (
            "nowv_get_conversation_status",
            {"p_user_id": USER_ID},
        ),
    ]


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


def test_create_product_share_message_persists_server_snapshot():
    repository, client = make_repository()
    snapshot = {
        "product_id": "2c864d20-51b7-4c6a-8d3e-9f1234567890",
        "name": "Sample product",
        "seller": {"user_id": "NOWV-OTHER001"},
        "images": [],
    }
    client.table_responses["nowv_messages"] = [[
        {
            "message_id": MESSAGE_ID,
            "conversation_id": CONVERSATION_ID,
            "sender_id": USER_ID,
            "body": "Product shared",
            "message_type": "product",
            "shared_product_snapshot": snapshot,
        }
    ]]

    result = repository.create_product_share_message(
        conversation_id=CONVERSATION_ID,
        sender_id=USER_ID,
        snapshot=snapshot,
    )

    assert result["message_id"] == MESSAGE_ID
    assert result["message_type"] == "product"
    assert result["shared_product_snapshot"] == snapshot

    table_name, query = client.table_calls[0]
    assert table_name == "nowv_messages"
    assert methods(query, "insert")[0][1] == ({
        "conversation_id": CONVERSATION_ID,
        "sender_id": USER_ID,
        "body": "Product shared",
        "message_type": "product",
        "shared_product_snapshot": snapshot,
    },)


def test_create_message_persists_reply_message_id():
    repository, client = make_repository()
    reply_id = "2c864d20-51b7-4c6a-8d3e-9f1234567890"
    client.table_responses["nowv_messages"] = [[
        {
            "message_id": MESSAGE_ID,
            "conversation_id": CONVERSATION_ID,
            "sender_id": USER_ID,
            "body": "A reply",
            "reply_to_message_id": reply_id,
        }
    ]]

    result = repository.create_message(
        conversation_id=CONVERSATION_ID,
        sender_id=USER_ID,
        body="A reply",
        reply_to_message_id=reply_id,
    )

    assert result["reply_to_message_id"] == reply_id
    _, query = client.table_calls[0]
    assert methods(query, "insert")[0][1] == ({
        "conversation_id": CONVERSATION_ID,
        "sender_id": USER_ID,
        "body": "A reply",
        "reply_to_message_id": reply_id,
    },)


def test_create_message_persists_forwarded_message_id():
    repository, client = make_repository()
    forwarded_id = "2c864d20-51b7-4c6a-8d3e-9f1234567890"
    client.table_responses["nowv_messages"] = [[
        {
            "message_id": MESSAGE_ID,
            "conversation_id": CONVERSATION_ID,
            "sender_id": USER_ID,
            "body": "Forwarded text",
            "forwarded_from_message_id": forwarded_id,
        }
    ]]

    result = repository.create_message(
        conversation_id=CONVERSATION_ID,
        sender_id=USER_ID,
        body="Forwarded text",
        forwarded_from_message_id=forwarded_id,
    )

    assert result["forwarded_from_message_id"] == forwarded_id
    _, query = client.table_calls[0]
    assert methods(query, "insert")[0][1] == ({
        "conversation_id": CONVERSATION_ID,
        "sender_id": USER_ID,
        "body": "Forwarded text",
        "forwarded_from_message_id": forwarded_id,
    },)


def test_get_message_for_reply_filters_conversation_and_deleted_messages():
    repository, client = make_repository()
    client.table_responses["nowv_messages"] = [[
        {
            "message_id": MESSAGE_ID,
            "conversation_id": CONVERSATION_ID,
            "sender_id": USER_ID,
            "body": "Original message",
        }
    ]]

    result = repository.get_message_for_reply(
        conversation_id=CONVERSATION_ID,
        message_id=MESSAGE_ID,
    )

    assert result["message_id"] == MESSAGE_ID
    _, query = client.table_calls[0]
    assert methods(query, "eq") == [
        ("eq", ("conversation_id", CONVERSATION_ID), {}),
        ("eq", ("message_id", MESSAGE_ID), {}),
    ]
    assert methods(query, "is_") == [
        ("is_", ("deleted_at", "null"), {})
    ]
    assert methods(query, "limit") == [
        ("limit", (1,), {})
    ]


def test_get_message_for_reply_returns_none_when_unavailable():
    repository, client = make_repository()
    client.table_responses["nowv_messages"] = [[]]

    result = repository.get_message_for_reply(
        conversation_id=CONVERSATION_ID,
        message_id=MESSAGE_ID,
    )

    assert result is None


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
    client.rpc_responses["nowv_list_visible_messages"] = [{
        "message_id": MESSAGE_ID,
        "conversation_id": CONVERSATION_ID,
        "sender_id": USER_ID,
        "body": "Hello",
        "created_at": "2026-11-25T01:00:00+00:00",
        "private_test_field": "must not escape",
    }]

    result = repository.list_messages(
        user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        offset=20,
        limit=10,
    )

    assert result == [{
        "message_id": MESSAGE_ID,
        "conversation_id": CONVERSATION_ID,
        "sender_id": USER_ID,
        "body": "Hello",
        "created_at": "2026-11-25T01:00:00+00:00",
    }]
    assert client.rpc_calls == [(
        "nowv_list_visible_messages",
        {
            "p_user_id": USER_ID,
            "p_conversation_id": CONVERSATION_ID,
            "p_offset": 20,
            "p_limit": 10,
        },
    )]

def test_list_message_reply_previews_filters_conversation_and_deleted():
    repository, client = make_repository()
    original_id = "44444444-4444-4444-8444-444444444444"
    client.rpc_responses[
        "nowv_list_visible_message_reply_previews"
    ] = [{
        "message_id": original_id,
        "conversation_id": CONVERSATION_ID,
        "sender_id": OTHER_USER_ID,
        "body": "Original message",
        "message_type": "text",
    }]

    result = repository.list_message_reply_previews(
        user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        message_ids=[original_id],
    )

    assert result == [{
        "message_id": original_id,
        "conversation_id": CONVERSATION_ID,
        "sender_id": OTHER_USER_ID,
        "body": "Original message",
        "message_type": "text",
    }]
    assert client.rpc_calls == [(
        "nowv_list_visible_message_reply_previews",
        {
            "p_user_id": USER_ID,
            "p_conversation_id": CONVERSATION_ID,
            "p_message_ids": [original_id],
        },
    )]

def test_list_message_reply_previews_skips_empty_id_list():
    repository, client = make_repository()

    assert repository.list_message_reply_previews(
        user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        message_ids=[],
    ) == []
    assert client.rpc_calls == []
    assert client.table_calls == []

def test_get_text_message_excludes_soft_deleted_messages():
    repository, client = make_repository()

    assert repository.get_text_message(
        conversation_id=CONVERSATION_ID,
        message_id=MESSAGE_ID,
    ) is None

    _, query = client.table_calls[0]
    assert methods(query, "is_") == [
        ("is_", ("deleted_at", "null"), {})
    ]


def test_get_voice_message_excludes_soft_deleted_messages():
    repository, client = make_repository()

    assert repository.get_voice_message(
        conversation_id=CONVERSATION_ID,
        message_id=MESSAGE_ID,
    ) is None

    _, query = client.table_calls[0]
    assert methods(query, "is_") == [
        ("is_", ("deleted_at", "null"), {})
    ]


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


def test_set_typing_status_calls_authenticated_rpc():
    repository, client = make_repository()
    client.rpc_responses["nowv_set_conversation_typing"] = None

    assert repository.set_typing_status(
        conversation_id=CONVERSATION_ID,
        user_id=USER_ID,
        is_typing=True,
    ) is None
    assert client.rpc_calls == [(
        "nowv_set_conversation_typing",
        {
            "p_conversation_id": CONVERSATION_ID,
            "p_user_id": USER_ID,
            "p_is_typing": True,
        },
    )]


def test_is_peer_typing_returns_boolean_from_rpc():
    repository, client = make_repository()
    client.rpc_responses["nowv_is_peer_typing"] = True

    assert repository.is_peer_typing(
        conversation_id=CONVERSATION_ID,
        user_id=USER_ID,
    ) is True
    assert client.rpc_calls == [(
        "nowv_is_peer_typing",
        {
            "p_conversation_id": CONVERSATION_ID,
            "p_user_id": USER_ID,
        },
    )]


def test_is_peer_typing_rejects_invalid_rpc_result():
    repository, client = make_repository()
    client.rpc_responses["nowv_is_peer_typing"] = "true"

    import pytest
    with pytest.raises(RuntimeError, match="invalid typing status"):
        repository.is_peer_typing(
            conversation_id=CONVERSATION_ID,
            user_id=USER_ID,
        )


def test_list_message_updates_calls_rpc_and_validates_messages():
    from datetime import datetime, timezone

    repository, client = make_repository()
    created_at = "2026-12-06T11:00:00+00:00"
    updated_at = "2026-12-06T11:59:30+00:00"
    client.rpc_responses["nowv_list_visible_message_updates"] = {
        "server_time": "2026-12-06T12:00:00+00:00",
        "messages": [{
            "message_id": MESSAGE_ID,
            "conversation_id": CONVERSATION_ID,
            "sender_id": OTHER_USER_ID,
            "body": "Hello",
            "created_at": created_at,
            "updated_at": updated_at,
            "translated_text": "Sannu",
            "private_internal_field": "must not escape",
        }],
    }

    cursor = datetime(2026, 12, 6, 11, 59, tzinfo=timezone.utc)
    result = repository.list_message_updates(
        user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        since=cursor,
    )

    assert result["server_time"] == "2026-12-06T12:00:00+00:00"
    assert result["messages"] == [{
        "message_id": MESSAGE_ID,
        "conversation_id": CONVERSATION_ID,
        "sender_id": OTHER_USER_ID,
        "body": "Hello",
        "created_at": created_at,
        "updated_at": updated_at,
        "translated_text": "Sannu",
    }]
    assert client.rpc_calls == [(
        "nowv_list_visible_message_updates",
        {
            "p_user_id": USER_ID,
            "p_conversation_id": CONVERSATION_ID,
            "p_since": cursor.isoformat(),
        },
    )]


@pytest.mark.parametrize(
    "response",
    [
        None,
        [],
        {},
        {"server_time": "invalid", "messages": []},
        {"server_time": "2026-12-06T12:00:00", "messages": []},
        {"server_time": "2026-12-06T12:00:00+00:00", "messages": None},
        {
            "server_time": "2026-12-06T12:00:00+00:00",
            "messages": [{"message_id": "invalid"}],
        },
        {
            "server_time": "2026-12-06T12:00:00+00:00",
            "messages": [{
                "message_id": MESSAGE_ID,
                "conversation_id": CONVERSATION_ID,
                "created_at": "2026-12-06T11:00:00+00:00",
                "updated_at": "invalid",
            }],
        },
    ],
)
def test_list_message_updates_rejects_malformed_rpc_response(response):
    repository, client = make_repository()
    client.rpc_responses["nowv_list_visible_message_updates"] = response

    with pytest.raises(RuntimeError):
        repository.list_message_updates(
            user_id=USER_ID,
            conversation_id=CONVERSATION_ID,
            since=__import__("datetime").datetime(
                2026, 12, 6, 11, 59,
                tzinfo=__import__("datetime").timezone.utc,
            ),
        )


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
    assert methods(query, "is_") == [
        ("is_", ("deleted_at", "null"), {})
    ]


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



def test_edit_text_message_calls_rpc_and_validates_result():
    repository, client = make_repository()
    edited_message = {
        "message_id": MESSAGE_ID,
        "conversation_id": CONVERSATION_ID,
        "sender_id": USER_ID,
        "message_type": "text",
        "body": "Updated text",
        "edited_at": "2026-11-27T15:00:00+00:00",
        "translated_text_audio_storage_path": f"{CONVERSATION_ID}/text-audio/old.wav",
    }
    client.rpc_responses["nowv_edit_text_message"] = {
        "message": edited_message,
        "previous_translated_text_audio_storage_path": (
            f"{CONVERSATION_ID}/text-audio/old.wav"
        ),
    }

    result = repository.edit_text_message(
        user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        message_id=MESSAGE_ID,
        body="Updated text",
    )

    assert result["message"]["body"] == "Updated text"
    assert result["message"]["edited_at"] == "2026-11-27T15:00:00+00:00"
    assert "translated_text_audio_storage_path" not in result["message"]
    assert result["previous_translated_text_audio_storage_path"] == (
        f"{CONVERSATION_ID}/text-audio/old.wav"
    )
    assert client.rpc_calls == [(
        "nowv_edit_text_message",
        {
            "p_user_id": USER_ID,
            "p_conversation_id": CONVERSATION_ID,
            "p_message_id": MESSAGE_ID,
            "p_body": "Updated text",
        },
    )]


def test_edit_text_message_rejects_unsafe_previous_audio_path():
    repository, client = make_repository()
    client.rpc_responses["nowv_edit_text_message"] = {
        "message": {
            "message_id": MESSAGE_ID,
            "conversation_id": CONVERSATION_ID,
            "sender_id": USER_ID,
            "message_type": "text",
            "body": "Updated text",
            "edited_at": "2026-11-27T15:00:00+00:00",
        },
        "previous_translated_text_audio_storage_path": (
            f"{CONVERSATION_ID}/../other-conversation/old.wav"
        ),
    }

    with pytest.raises(RuntimeError, match="invalid private storage path"):
        repository.edit_text_message(
            user_id=USER_ID,
            conversation_id=CONVERSATION_ID,
            message_id=MESSAGE_ID,
            body="Updated text",
        )


def test_delete_message_calls_rpc_and_validates_private_paths():
    repository, client = make_repository()
    deleted_at = "2026-11-27T15:05:00+00:00"
    client.rpc_responses["nowv_delete_message"] = {
        "message_id": MESSAGE_ID,
        "deleted_at": deleted_at,
        "audio_storage_path": f"{CONVERSATION_ID}/voice/original.wav",
        "translated_audio_storage_path": f"{CONVERSATION_ID}/voice/translated.wav",
        "translated_text_audio_storage_path": None,
        "attachment_storage_path": f"{CONVERSATION_ID}/attachments/photo.jpg",
    }

    result = repository.delete_message(
        user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        message_id=MESSAGE_ID,
    )

    assert result == {
        "message_id": MESSAGE_ID,
        "deleted_at": deleted_at,
        "audio_storage_path": f"{CONVERSATION_ID}/voice/original.wav",
        "translated_audio_storage_path": f"{CONVERSATION_ID}/voice/translated.wav",
        "translated_text_audio_storage_path": None,
        "attachment_storage_path": f"{CONVERSATION_ID}/attachments/photo.jpg",
    }
    assert client.rpc_calls == [(
        "nowv_delete_message",
        {
            "p_user_id": USER_ID,
            "p_conversation_id": CONVERSATION_ID,
            "p_message_id": MESSAGE_ID,
        },
    )]


def test_delete_message_rejects_unsafe_storage_path():
    repository, client = make_repository()
    client.rpc_responses["nowv_delete_message"] = {
        "message_id": MESSAGE_ID,
        "deleted_at": "2026-11-27T15:05:00+00:00",
        "audio_storage_path": f"{CONVERSATION_ID}/../private/secret.wav",
    }

    with pytest.raises(RuntimeError, match="invalid private storage path"):
        repository.delete_message(
            user_id=USER_ID,
            conversation_id=CONVERSATION_ID,
            message_id=MESSAGE_ID,
        )


def test_add_message_reaction_returns_validated_row():
    repository, client = make_repository()
    client.rpc_responses["nowv_add_message_reaction"] = [{
        "reaction_id": "d903895d-68e1-4a26-a603-95e6814f27f1",
        "conversation_id": CONVERSATION_ID,
        "message_id": MESSAGE_ID,
        "user_id": USER_ID,
        "emoji": "👍",
        "created_at": "2026-11-27T15:10:00+00:00",
    }]

    result = repository.add_message_reaction(
        user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        message_id=MESSAGE_ID,
        emoji="👍",
    )

    assert result["emoji"] == "👍"
    assert result["user_id"] == USER_ID
    assert client.rpc_calls == [(
        "nowv_add_message_reaction",
        {
            "p_user_id": USER_ID,
            "p_conversation_id": CONVERSATION_ID,
            "p_message_id": MESSAGE_ID,
            "p_emoji": "👍",
        },
    )]


def test_add_message_reaction_returns_none_when_duplicate():
    repository, client = make_repository()
    client.rpc_responses["nowv_add_message_reaction"] = []

    result = repository.add_message_reaction(
        user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        message_id=MESSAGE_ID,
        emoji="👍",
    )

    assert result is None


def test_remove_message_reaction_calls_rpc():
    repository, client = make_repository()
    client.rpc_responses["nowv_remove_message_reaction"] = True

    result = repository.remove_message_reaction(
        user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        message_id=MESSAGE_ID,
        emoji="👍",
    )

    assert result is True
    assert client.rpc_calls == [(
        "nowv_remove_message_reaction",
        {
            "p_user_id": USER_ID,
            "p_conversation_id": CONVERSATION_ID,
            "p_message_id": MESSAGE_ID,
            "p_emoji": "👍",
        },
    )]


@pytest.mark.parametrize("response", [None, 1, "true"])
def test_remove_message_reaction_rejects_malformed_result(response):
    repository, client = make_repository()
    client.rpc_responses["nowv_remove_message_reaction"] = response

    with pytest.raises(RuntimeError, match="invalid reaction-removal result"):
        repository.remove_message_reaction(
            user_id=USER_ID,
            conversation_id=CONVERSATION_ID,
            message_id=MESSAGE_ID,
            emoji="👍",
        )

@pytest.mark.parametrize(
    ("sqlstate", "expected_error"),
    [
        ("P0002", RepositoryRecordNotFoundError),
        ("22023", RepositoryInvalidInputError),
    ],
)
def test_action_rpc_maps_expected_postgres_errors(sqlstate, expected_error):
    repository, client = make_repository()

    class FailedQuery:
        def execute(self):
            raise APIError({"code": sqlstate, "message": "database error"})

    client.rpc = lambda function_name, params: FailedQuery()
    with pytest.raises(expected_error):
        repository.delete_message(
            user_id=USER_ID,
            conversation_id=CONVERSATION_ID,
            message_id=MESSAGE_ID,
        )


def test_get_message_for_forward_filters_to_non_deleted_text_messages():
    repository, client = make_repository()
    client.table_responses["nowv_messages"] = [[
        {
            "message_id": MESSAGE_ID,
            "conversation_id": CONVERSATION_ID,
            "sender_id": USER_ID,
            "body": "Original text",
            "message_type": "text",
        }
    ]]

    result = repository.get_message_for_forward(message_id=MESSAGE_ID)

    assert result["message_id"] == MESSAGE_ID
    assert result["conversation_id"] == CONVERSATION_ID

    _, query = client.table_calls[0]
    assert methods(query, "eq") == [
        ("eq", ("message_id", MESSAGE_ID), {}),
        ("eq", ("message_type", "text"), {}),
    ]
    assert methods(query, "is_") == [
        ("is_", ("deleted_at", "null"), {}),
    ]
    assert methods(query, "limit") == [
        ("limit", (1,), {}),
    ]


def test_get_message_for_forward_returns_none_when_unavailable():
    repository, client = make_repository()
    client.table_responses["nowv_messages"] = [[]]

    assert repository.get_message_for_forward(message_id=MESSAGE_ID) is None


def test_list_incoming_messages_validates_marketplace_offer_id():
    repository, client = make_repository()
    offer_id = "22222222-2222-4222-8222-222222222222"

    client.rpc_responses["nowv_get_incoming_messages"] = {
        "server_time": "2026-11-25T14:02:00+00:00",
        "messages": [{
            "message_id": MESSAGE_ID,
            "conversation_id": CONVERSATION_ID,
            "sender_id": OTHER_USER_ID,
            "sender_display_name": "Other User",
            "body": "Structured offer",
            "created_at": "2026-11-25T14:01:00+00:00",
            "marketplace_offer_id": offer_id,
        }],
    }

    result = repository.list_incoming_messages(user_id=USER_ID)

    assert result["messages"][0]["marketplace_offer_id"] == offer_id


def test_list_incoming_messages_rejects_invalid_marketplace_offer_id():
    repository, client = make_repository()

    client.rpc_responses["nowv_get_incoming_messages"] = {
        "server_time": "2026-11-25T14:02:00+00:00",
        "messages": [{
            "message_id": MESSAGE_ID,
            "conversation_id": CONVERSATION_ID,
            "sender_id": OTHER_USER_ID,
            "sender_display_name": "Other User",
            "body": "Structured offer",
            "created_at": "2026-11-25T14:01:00+00:00",
            "marketplace_offer_id": "not-a-uuid",
        }],
    }

    with pytest.raises(RuntimeError, match="incoming marketplace offer ID"):
        repository.list_incoming_messages(user_id=USER_ID)
