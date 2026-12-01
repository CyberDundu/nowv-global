from types import SimpleNamespace

import pytest

from app.repositories.supabase_calling import SupabaseCallingRepository
from app.services.calling import (
    CallConflictError,
    CallNotFoundError,
    CallServiceUnavailableError,
    InvalidCallRequestError,
)


CALL_ID = "11111111-1111-4111-8111-111111111111"
CONVERSATION_ID = "22222222-2222-4222-8222-222222222222"
CALLER_ID = "NOWV-CALLER001"
RECIPIENT_ID = "NOWV-RECIPIENT01"


def make_record(**overrides):
    record = {
        "call_id": CALL_ID,
        "conversation_id": CONVERSATION_ID,
        "caller_id": CALLER_ID,
        "recipient_id": RECIPIENT_ID,
        "call_type": "voice",
        "status": "ringing",
    }
    record.update(overrides)
    return record


class FakeDatabaseError(Exception):
    def __init__(self, code):
        super().__init__("database detail")
        self.code = code


class FakeQuery:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def _record(self, method, *args, **kwargs):
        self.calls.append((method, args, kwargs))
        return self

    def select(self, *args, **kwargs):
        return self._record("select", *args, **kwargs)

    def eq(self, *args, **kwargs):
        return self._record("eq", *args, **kwargs)

    def limit(self, *args, **kwargs):
        return self._record("limit", *args, **kwargs)

    def execute(self):
        self.calls.append(("execute", (), {}))
        if isinstance(self.response, Exception):
            raise self.response
        return SimpleNamespace(data=self.response)


class FakeSupabaseClient:
    def __init__(self):
        self.rpc_responses = {}
        self.rpc_calls = []
        self.table_responses = {}
        self.table_calls = []

    def rpc(self, function_name, params):
        self.rpc_calls.append((function_name, params))
        return FakeQuery(self.rpc_responses.get(function_name, []))

    def table(self, table_name):
        query = FakeQuery(self.table_responses.get(table_name, []))
        self.table_calls.append((table_name, query))
        return query


def make_repository():
    client = FakeSupabaseClient()
    return SupabaseCallingRepository(client), client


def test_create_call_invokes_expected_rpc():
    repository, client = make_repository()
    client.rpc_responses["nowv_create_call"] = make_record()

    result = repository.create_call(
        user_id=CALLER_ID,
        conversation_id=CONVERSATION_ID,
        call_type="video",
    )

    assert result["call_id"] == CALL_ID
    assert client.rpc_calls == [(
        "nowv_create_call",
        {
            "p_user_id": CALLER_ID,
            "p_conversation_id": CONVERSATION_ID,
            "p_call_type": "video",
        },
    )]


def test_transition_call_invokes_expected_rpc():
    repository, client = make_repository()
    client.rpc_responses["nowv_transition_call"] = make_record(
        status="accepted"
    )

    result = repository.transition_call(
        user_id=RECIPIENT_ID,
        call_id=CALL_ID,
        action="accept",
    )

    assert result["status"] == "accepted"
    assert client.rpc_calls == [(
        "nowv_transition_call",
        {
            "p_user_id": RECIPIENT_ID,
            "p_call_id": CALL_ID,
            "p_action": "accept",
        },
    )]


def test_list_incoming_calls_invokes_expected_rpc():
    repository, client = make_repository()
    incoming = make_record()
    incoming.pop("recipient_id")
    incoming["caller_username"] = "caller"
    incoming["caller_display_name"] = "Caller"
    client.rpc_responses["nowv_list_incoming_calls"] = [incoming]

    result = repository.list_incoming_calls(user_id=RECIPIENT_ID)

    assert len(result) == 1
    assert result[0]["caller_username"] == "caller"
    assert client.rpc_calls == [(
        "nowv_list_incoming_calls",
        {"p_user_id": RECIPIENT_ID},
    )]


def test_list_incoming_calls_accepts_empty_list():
    repository, client = make_repository()
    client.rpc_responses["nowv_list_incoming_calls"] = []

    assert repository.list_incoming_calls(user_id=RECIPIENT_ID) == []


def test_list_conversation_calls_selects_limited_conversation_history():
    repository, client = make_repository()
    client.table_responses["nowv_calls"] = [
        make_record(status="missed")
    ]

    result = repository.list_conversation_calls(
        conversation_id=CONVERSATION_ID
    )

    assert len(result) == 1
    assert result[0]["status"] == "missed"
    table_name, query = client.table_calls[0]
    assert table_name == "nowv_calls"
    assert ("select", ("*",), {}) in query.calls
    assert ("eq", ("conversation_id", CONVERSATION_ID), {}) in query.calls
    assert ("limit", (100,), {}) in query.calls


def test_list_conversation_calls_rejects_non_list_response():
    repository, client = make_repository()
    client.table_responses["nowv_calls"] = None

    with pytest.raises(CallServiceUnavailableError):
        repository.list_conversation_calls(
            conversation_id=CONVERSATION_ID
        )


def test_get_call_selects_by_call_id():
    repository, client = make_repository()
    client.table_responses["nowv_calls"] = [make_record()]

    result = repository.get_call(CALL_ID)

    assert result["call_id"] == CALL_ID
    table_name, query = client.table_calls[0]
    assert table_name == "nowv_calls"
    assert ("select", ("*",), {}) in query.calls
    assert ("eq", ("call_id", CALL_ID), {}) in query.calls
    assert ("limit", (1,), {}) in query.calls


def test_get_call_returns_none_when_missing():
    repository, client = make_repository()
    client.table_responses["nowv_calls"] = []

    assert repository.get_call(CALL_ID) is None


def test_get_call_rejects_ambiguous_result():
    repository, client = make_repository()
    client.table_responses["nowv_calls"] = [
        make_record(),
        make_record(),
    ]

    with pytest.raises(CallServiceUnavailableError):
        repository.get_call(CALL_ID)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("call_id", "not-a-uuid"),
        ("conversation_id", "not-a-uuid"),
        ("caller_id", None),
        ("call_type", "audio"),
        ("status", "connected"),
        ("recipient_id", None),
    ],
)
def test_record_rejects_invalid_database_fields(field, value):
    repository, client = make_repository()
    record = make_record()
    record[field] = value
    client.rpc_responses["nowv_create_call"] = record

    with pytest.raises(CallServiceUnavailableError):
        repository.create_call(
            user_id=CALLER_ID,
            conversation_id=CONVERSATION_ID,
            call_type="voice",
        )


@pytest.mark.parametrize(
    ("code", "expected_error"),
    [
        ("P0002", CallNotFoundError),
        ("22023", InvalidCallRequestError),
        ("55000", CallConflictError),
        ("08006", CallServiceUnavailableError),
    ],
)
def test_rpc_maps_database_errors(code, expected_error):
    repository, client = make_repository()
    client.rpc_responses["nowv_create_call"] = FakeDatabaseError(code)

    with pytest.raises(expected_error):
        repository.create_call(
            user_id=CALLER_ID,
            conversation_id=CONVERSATION_ID,
            call_type="voice",
        )


def test_rpc_does_not_expose_database_error_details():
    repository, client = make_repository()
    client.rpc_responses["nowv_create_call"] = FakeDatabaseError("08006")

    with pytest.raises(CallServiceUnavailableError) as exc_info:
        repository.create_call(
            user_id=CALLER_ID,
            conversation_id=CONVERSATION_ID,
            call_type="voice",
        )

    assert "database detail" not in str(exc_info.value)


@pytest.mark.parametrize("response", [None, {}, "invalid"])
def test_rpc_rejects_invalid_call_record_response(response):
    repository, client = make_repository()
    client.rpc_responses["nowv_create_call"] = response

    with pytest.raises(CallServiceUnavailableError):
        repository.create_call(
            user_id=CALLER_ID,
            conversation_id=CONVERSATION_ID,
            call_type="voice",
        )


def test_incoming_rpc_rejects_non_list_response():
    repository, client = make_repository()
    client.rpc_responses["nowv_list_incoming_calls"] = {"call_id": CALL_ID}

    with pytest.raises(CallServiceUnavailableError):
        repository.list_incoming_calls(user_id=RECIPIENT_ID)


def test_get_call_maps_database_error():
    repository, client = make_repository()
    client.table_responses["nowv_calls"] = FakeDatabaseError("08006")

    with pytest.raises(CallServiceUnavailableError):
        repository.get_call(CALL_ID)
