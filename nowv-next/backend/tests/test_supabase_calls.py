from types import SimpleNamespace

import pytest

from app.repositories.supabase_calls import SupabaseCallsRepository


CALL_ID = "1b753c1f-42a0-4b5c-9e1b-2a1e4c7d8901"
CONVERSATION_ID = "5ce4a2a8-0c01-4d5a-9c93-6a237e4f0123"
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

    def eq(self, *args, **kwargs):
        return self._record("eq", *args, **kwargs)

    def gt(self, *args, **kwargs):
        return self._record("gt", *args, **kwargs)

    def order(self, *args, **kwargs):
        return self._record("order", *args, **kwargs)

    def limit(self, *args, **kwargs):
        return self._record("limit", *args, **kwargs)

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
    return SupabaseCallsRepository(client), client


def methods(query, name):
    return [call for call in query.calls if call[0] == name]


def call_row():
    return {
        "call_id": CALL_ID,
        "conversation_id": CONVERSATION_ID,
        "caller_id": USER_ID,
        "callee_id": OTHER_USER_ID,
        "status": "ringing",
        "created_at": "2026-11-26T14:00:00+00:00",
        "expires_at": "2026-11-26T14:00:45+00:00",
        "accepted_at": None,
        "ended_at": None,
    }


def test_membership_check():
    repository, client = make_repository()
    client.table_responses["nowv_conversation_participants"] = [
        [{"user_id": USER_ID}]
    ]

    assert repository.is_conversation_member(
        conversation_id=CONVERSATION_ID,
        user_id=USER_ID,
    ) is True

    table_name, query = client.table_calls[0]
    assert table_name == "nowv_conversation_participants"
    assert methods(query, "eq") == [
        ("eq", ("conversation_id", CONVERSATION_ID), {}),
        ("eq", ("user_id", USER_ID), {}),
    ]
    assert methods(query, "limit")[0][1] == (1,)


def test_membership_check_returns_false():
    repository, client = make_repository()
    client.table_responses["nowv_conversation_participants"] = [[]]

    assert repository.is_conversation_member(
        conversation_id=CONVERSATION_ID,
        user_id=USER_ID,
    ) is False


def test_create_call_uses_rpc_and_validates_result():
    repository, client = make_repository()
    client.rpc_responses["nowv_create_audio_call"] = [{
        "call_id": CALL_ID,
        "status": "ringing",
        "created_at": "2026-11-26T14:00:00+00:00",
        "expires_at": "2026-11-26T14:00:45+00:00",
    }]

    result = repository.create_call(
        conversation_id=CONVERSATION_ID,
        caller_id=USER_ID,
        callee_id=OTHER_USER_ID,
    )

    assert result["call_id"] == CALL_ID
    assert result["conversation_id"] == CONVERSATION_ID
    assert result["caller_id"] == USER_ID
    assert result["callee_id"] == OTHER_USER_ID
    assert result["status"] == "ringing"
    assert client.rpc_calls == [(
        "nowv_create_audio_call",
        {
            "p_conversation_id": CONVERSATION_ID,
            "p_caller_id": USER_ID,
            "p_callee_id": OTHER_USER_ID,
        },
    )]


@pytest.mark.parametrize("response", [[], [{"call_id": "invalid"}]])
def test_create_call_rejects_invalid_rpc_response(response):
    repository, client = make_repository()
    client.rpc_responses["nowv_create_audio_call"] = response

    with pytest.raises(RuntimeError):
        repository.create_call(
            conversation_id=CONVERSATION_ID,
            caller_id=USER_ID,
            callee_id=OTHER_USER_ID,
        )


def test_get_call_returns_validated_record():
    repository, client = make_repository()
    client.table_responses["nowv_calls"] = [[call_row()]]

    result = repository.get_call(CALL_ID)

    assert result["call_id"] == CALL_ID
    assert result["conversation_id"] == CONVERSATION_ID
    table_name, query = client.table_calls[0]
    assert table_name == "nowv_calls"
    assert methods(query, "eq")[0][1] == ("call_id", CALL_ID)


def test_get_call_returns_none_when_missing():
    repository, client = make_repository()
    client.table_responses["nowv_calls"] = [[]]

    assert repository.get_call(CALL_ID) is None


def test_get_call_rejects_invalid_record():
    repository, client = make_repository()
    row = call_row()
    row["call_id"] = "invalid"
    client.table_responses["nowv_calls"] = [[row]]

    with pytest.raises(RuntimeError):
        repository.get_call(CALL_ID)


def test_list_incoming_calls_filters_recipient_state_and_expiry():
    repository, client = make_repository()
    row = call_row()
    client.table_responses["nowv_calls"] = [[row]]

    result = repository.list_incoming_calls(
        callee_id=OTHER_USER_ID,
        limit=12,
    )

    assert result == [row]
    table_name, query = client.table_calls[0]
    assert table_name == "nowv_calls"
    assert methods(query, "eq") == [
        ("eq", ("callee_id", OTHER_USER_ID), {}),
        ("eq", ("status", "ringing"), {}),
    ]
    expiry_filter = methods(query, "gt")[0]
    assert expiry_filter[1][0] == "expires_at"
    assert isinstance(expiry_filter[1][1], str)
    assert methods(query, "order") == [
        ("order", ("created_at",), {"desc": True}),
    ]
    assert methods(query, "limit") == [
        ("limit", (12,), {}),
    ]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("callee_id", USER_ID),
        ("status", "accepted"),
    ],
)
def test_list_incoming_calls_rejects_rows_outside_filter(field, value):
    repository, client = make_repository()
    row = call_row()
    row[field] = value
    client.table_responses["nowv_calls"] = [[row]]

    with pytest.raises(RuntimeError):
        repository.list_incoming_calls(callee_id=OTHER_USER_ID)


@pytest.mark.parametrize("limit", [0, -1, 21, True, "20"])
def test_list_incoming_calls_rejects_invalid_limit(limit):
    repository, client = make_repository()

    with pytest.raises(ValueError):
        repository.list_incoming_calls(
            callee_id=OTHER_USER_ID,
            limit=limit,
        )

    assert client.table_calls == []


def test_transition_call_uses_rpc():
    repository, client = make_repository()
    client.rpc_responses["nowv_transition_audio_call"] = [{
        "succeeded": True,
        "resulting_status": "accepted",
    }]

    result = repository.transition_call(
        call_id=CALL_ID,
        actor_id=OTHER_USER_ID,
        action="accept",
    )

    assert result == {"succeeded": True, "status": "accepted"}
    assert client.rpc_calls == [(
        "nowv_transition_audio_call",
        {
            "p_call_id": CALL_ID,
            "p_actor_id": OTHER_USER_ID,
            "p_action": "accept",
        },
    )]


@pytest.mark.parametrize(
    "response",
    [
        [],
        [{"succeeded": 1, "resulting_status": "accepted"}],
        [{"succeeded": True, "resulting_status": ""}],
        [{"succeeded": True, "resulting_status": 1}],
    ],
)
def test_transition_call_rejects_invalid_response(response):
    repository, client = make_repository()
    client.rpc_responses["nowv_transition_audio_call"] = response

    with pytest.raises(RuntimeError):
        repository.transition_call(
            call_id=CALL_ID,
            actor_id=OTHER_USER_ID,
            action="accept",
        )


@pytest.mark.parametrize(
    ("rpc_result", "expected"),
    [
        (17, 17),
        (None, None),
    ],
)
def test_send_signal_returns_rpc_result(rpc_result, expected):
    repository, client = make_repository()
    client.rpc_responses["nowv_send_audio_signal"] = rpc_result

    result = repository.send_signal(
        call_id=CALL_ID,
        sender_id=USER_ID,
        signal_type="offer",
        payload={"sdp": "v=0"},
    )

    assert result == expected
    assert client.rpc_calls == [(
        "nowv_send_audio_signal",
        {
            "p_call_id": CALL_ID,
            "p_sender_id": USER_ID,
            "p_signal_type": "offer",
            "p_payload": {"sdp": "v=0"},
        },
    )]


@pytest.mark.parametrize("invalid", [0, -1, True, "17", []])
def test_send_signal_rejects_invalid_rpc_result(invalid):
    repository, client = make_repository()
    client.rpc_responses["nowv_send_audio_signal"] = invalid

    with pytest.raises(RuntimeError):
        repository.send_signal(
            call_id=CALL_ID,
            sender_id=USER_ID,
            signal_type="offer",
            payload={"sdp": "v=0"},
        )


def test_list_signals_filters_by_authenticated_recipient_and_cursor():
    repository, client = make_repository()
    expected = {
        "signal_id": 7,
        "call_id": CALL_ID,
        "sender_id": USER_ID,
        "signal_type": "offer",
        "payload": {"sdp": "v=0"},
        "created_at": "2026-11-26T14:00:00+00:00",
    }
    client.table_responses["nowv_call_signals"] = [[expected]]

    result = repository.list_signals(
        call_id=CALL_ID,
        recipient_id=OTHER_USER_ID,
        after_signal_id=5,
        limit=20,
    )

    assert result == [expected]
    table_name, query = client.table_calls[0]
    assert table_name == "nowv_call_signals"
    assert methods(query, "eq") == [
        ("eq", ("call_id", CALL_ID), {}),
        ("eq", ("recipient_id", OTHER_USER_ID), {}),
    ]
    assert methods(query, "gt")[0][1] == ("signal_id", 5)
    assert methods(query, "order")[0][1] == ("signal_id",)
    assert methods(query, "limit")[0][1] == (20,)


@pytest.mark.parametrize(
    "invalid_row",
    [
        {**{
            "signal_id": 0,
            "call_id": CALL_ID,
            "sender_id": USER_ID,
            "signal_type": "offer",
            "payload": {},
        }},
        {
            "signal_id": 1,
            "call_id": OTHER_USER_ID,
            "sender_id": USER_ID,
            "signal_type": "offer",
            "payload": {},
        },
        {
            "signal_id": 1,
            "call_id": CALL_ID,
            "sender_id": OTHER_USER_ID,
            "signal_type": "offer",
            "payload": {},
        },
        {
            "signal_id": 1,
            "call_id": CALL_ID,
            "sender_id": USER_ID,
            "signal_type": "unknown",
            "payload": {},
        },
        {
            "signal_id": 1,
            "call_id": CALL_ID,
            "sender_id": USER_ID,
            "signal_type": "offer",
            "payload": [],
        },
    ],
)
def test_list_signals_rejects_invalid_rows(invalid_row):
    repository, client = make_repository()
    client.table_responses["nowv_call_signals"] = [[invalid_row]]

    with pytest.raises(RuntimeError):
        repository.list_signals(
            call_id=CALL_ID,
            recipient_id=OTHER_USER_ID,
            after_signal_id=0,
        )
