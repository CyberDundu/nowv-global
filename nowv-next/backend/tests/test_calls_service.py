import asyncio

import pytest

from app.services.calling import (
    CallConflictError,
    CallNotFoundError,
    CallingService,
    InvalidCallRequestError,
)


CALL_ID = "11111111-1111-4111-8111-111111111111"
CONVERSATION_ID = "22222222-2222-4222-8222-222222222222"
CALLER_ID = "NOWV-CALLER001"
RECIPIENT_ID = "NOWV-RECIPIENT01"
OUTSIDER_ID = "NOWV-OUTSIDER001"


def make_call(status="ringing", call_type="voice"):
    return {
        "call_id": CALL_ID,
        "conversation_id": CONVERSATION_ID,
        "caller_id": CALLER_ID,
        "recipient_id": RECIPIENT_ID,
        "call_type": call_type,
        "status": status,
    }


class FakeCallingRepository:
    def __init__(self):
        self.call = make_call()
        self.create_calls = []
        self.transition_calls = []
        self.incoming_calls = []
        self.conversation_history_calls = []
        self.conversation_calls = [self.call]
        self.lookup_calls = []
        self.create_result = self.call
        self.transition_result = self.call
        self.lookup_result = self.call
        self.error = None

    def create_call(self, **kwargs):
        self.create_calls.append(kwargs)
        if self.error:
            raise self.error
        return self.create_result

    def transition_call(self, **kwargs):
        self.transition_calls.append(kwargs)
        if self.error:
            raise self.error
        return self.transition_result

    def list_incoming_calls(self, **kwargs):
        self.incoming_calls.append(kwargs)
        if self.error:
            raise self.error
        return [self.call]

    def list_conversation_calls(self, **kwargs):
        self.conversation_history_calls.append(kwargs)
        if self.error:
            raise self.error
        return self.conversation_calls

    def get_call(self, call_id):
        self.lookup_calls.append(call_id)
        if self.error:
            raise self.error
        return self.lookup_result


class FakeTokenService:
    def __init__(self):
        self.calls = []

    def issue_token(self, **kwargs):
        self.calls.append(kwargs)
        return {
            "server_url": "wss://example.livekit.cloud",
            "token": "test-token",
            "expires_in_seconds": 3600,
        }


class FakeRoomManager:
    def __init__(self, error=None):
        self.calls = []
        self.error = error

    async def delete_room(self, call_id):
        self.calls.append(call_id)
        if self.error:
            raise self.error


def make_service(room_manager=None):
    repository = FakeCallingRepository()
    token_service = FakeTokenService()
    service = CallingService(
        repository,
        token_service,
        room_manager,
    )
    return service, repository, token_service


def test_create_call_uses_authenticated_user_and_normalizes_conversation_id():
    service, repository, _ = make_service()

    result = service.create_call(
        current_user_id=CALLER_ID,
        conversation_id=CONVERSATION_ID.upper(),
        call_type="voice",
    )

    assert result == repository.call
    assert repository.create_calls == [{
        "user_id": CALLER_ID,
        "conversation_id": CONVERSATION_ID,
        "call_type": "voice",
    }]


@pytest.mark.parametrize(
    ("conversation_id", "call_type"),
    [
        ("not-a-uuid", "voice"),
        (CONVERSATION_ID, "audio"),
    ],
)
def test_create_call_rejects_invalid_input(conversation_id, call_type):
    service, repository, _ = make_service()

    with pytest.raises(InvalidCallRequestError):
        service.create_call(
            current_user_id=CALLER_ID,
            conversation_id=conversation_id,
            call_type=call_type,
        )

    assert repository.create_calls == []


def test_list_incoming_calls_uses_authenticated_user():
    service, repository, _ = make_service()

    result = service.list_incoming_calls(current_user_id=RECIPIENT_ID)

    assert result == [repository.call]
    assert repository.incoming_calls == [{"user_id": RECIPIENT_ID}]


def test_list_conversation_calls_returns_only_participant_calls():
    service, repository, _ = make_service()
    other_call = make_call(status="missed")
    other_call["call_id"] = "33333333-3333-4333-8333-333333333333"
    other_call["caller_id"] = OUTSIDER_ID
    other_call["recipient_id"] = OUTSIDER_ID
    other_call["created_at"] = "2026-12-01T10:00:00Z"
    repository.conversation_calls = [
        {**repository.call, "created_at": "2026-12-01T09:00:00Z"},
        other_call,
    ]

    result = service.list_conversation_calls(
        current_user_id=RECIPIENT_ID,
        conversation_id=CONVERSATION_ID.upper(),
    )

    assert len(result) == 1
    assert result[0]["call_id"] == CALL_ID
    assert repository.conversation_history_calls == [{
        "conversation_id": CONVERSATION_ID,
    }]


def test_list_conversation_calls_rejects_invalid_uuid_before_lookup():
    service, repository, _ = make_service()

    with pytest.raises(InvalidCallRequestError):
        service.list_conversation_calls(
            current_user_id=CALLER_ID,
            conversation_id="invalid",
        )

    assert repository.conversation_history_calls == []


@pytest.mark.parametrize("user_id", [CALLER_ID, RECIPIENT_ID])
def test_get_call_allows_both_participants(user_id):
    service, repository, _ = make_service()

    result = service.get_call(
        current_user_id=user_id,
        call_id=CALL_ID,
    )

    assert result == repository.call
    assert repository.lookup_calls == [CALL_ID]


def test_get_call_rejects_unrelated_user():
    service, repository, _ = make_service()

    with pytest.raises(CallNotFoundError):
        service.get_call(
            current_user_id=OUTSIDER_ID,
            call_id=CALL_ID,
        )

    assert repository.lookup_calls == [CALL_ID]


def test_get_call_rejects_missing_call():
    service, repository, _ = make_service()
    repository.lookup_result = None

    with pytest.raises(CallNotFoundError):
        service.get_call(
            current_user_id=CALLER_ID,
            call_id=CALL_ID,
        )


def test_get_call_rejects_invalid_uuid_before_database_lookup():
    service, repository, _ = make_service()

    with pytest.raises(InvalidCallRequestError):
        service.get_call(
            current_user_id=CALLER_ID,
            call_id="invalid",
        )

    assert repository.lookup_calls == []


def test_token_is_issued_to_authenticated_caller_after_acceptance():
    service, repository, token_service = make_service()
    repository.call = make_call(status="accepted", call_type="video")
    repository.lookup_result = repository.call

    result = service.issue_token(
        current_user_id=CALLER_ID,
        call_id=CALL_ID,
    )

    assert result["token"] == "test-token"
    assert token_service.calls == [{
        "user_id": CALLER_ID,
        "call_id": CALL_ID,
        "call_type": "video",
    }]


def test_token_is_issued_to_authenticated_recipient_after_acceptance():
    service, repository, token_service = make_service()
    repository.call = make_call(status="accepted")
    repository.lookup_result = repository.call

    service.issue_token(
        current_user_id=RECIPIENT_ID,
        call_id=CALL_ID,
    )

    assert token_service.calls == [{
        "user_id": RECIPIENT_ID,
        "call_id": CALL_ID,
        "call_type": "voice",
    }]


@pytest.mark.parametrize(
    "status",
    ["ringing", "rejected", "cancelled", "missed", "ended"],
)
def test_token_is_not_issued_before_acceptance_or_after_termination(status):
    service, repository, token_service = make_service()
    repository.call = make_call(status=status)
    repository.lookup_result = repository.call

    with pytest.raises(CallConflictError):
        service.issue_token(
            current_user_id=CALLER_ID,
            call_id=CALL_ID,
        )

    assert token_service.calls == []


def test_unrelated_user_cannot_obtain_call_token():
    service, repository, token_service = make_service()
    repository.call = make_call(status="accepted")
    repository.lookup_result = repository.call

    with pytest.raises(CallNotFoundError):
        service.issue_token(
            current_user_id=OUTSIDER_ID,
            call_id=CALL_ID,
        )

    assert token_service.calls == []


def test_transition_call_uses_authenticated_user_and_action():
    service, repository, _ = make_service()

    result = asyncio.run(
        service.transition_call(
            current_user_id=RECIPIENT_ID,
            call_id=CALL_ID,
            action="accept",
        )
    )

    assert result == repository.call
    assert repository.transition_calls == [{
        "user_id": RECIPIENT_ID,
        "call_id": CALL_ID,
        "action": "accept",
    }]


def test_transition_call_rejects_invalid_action_before_database_lookup():
    service, repository, _ = make_service()

    with pytest.raises(InvalidCallRequestError):
        asyncio.run(
            service.transition_call(
                current_user_id=CALLER_ID,
                call_id=CALL_ID,
                action="join",
            )
        )

    assert repository.transition_calls == []


def test_transition_call_rejects_invalid_uuid_before_database_lookup():
    service, repository, _ = make_service()

    with pytest.raises(InvalidCallRequestError):
        asyncio.run(
            service.transition_call(
                current_user_id=CALLER_ID,
                call_id="invalid",
                action="cancel",
            )
        )

    assert repository.transition_calls == []


def test_room_cleanup_runs_after_call_ends():
    room_manager = FakeRoomManager()
    service, repository, _ = make_service(room_manager)
    repository.transition_result = make_call(status="ended")

    result = asyncio.run(
        service.transition_call(
            current_user_id=CALLER_ID,
            call_id=CALL_ID,
            action="end",
        )
    )

    assert result["status"] == "ended"
    assert room_manager.calls == [CALL_ID]


@pytest.mark.parametrize(
    "status",
    ["ringing", "accepted", "rejected", "cancelled", "missed"],
)
def test_room_cleanup_does_not_run_for_other_statuses(status):
    room_manager = FakeRoomManager()
    service, repository, _ = make_service(room_manager)
    repository.transition_result = make_call(status=status)

    asyncio.run(
        service.transition_call(
            current_user_id=CALLER_ID,
            call_id=CALL_ID,
            action="cancel",
        )
    )

    assert room_manager.calls == []


def test_room_cleanup_failure_does_not_reverse_completed_call(caplog):
    room_manager = FakeRoomManager(error=RuntimeError("LiveKit unavailable"))
    service, repository, _ = make_service(room_manager)
    repository.transition_result = make_call(status="ended")

    result = asyncio.run(
        service.transition_call(
            current_user_id=CALLER_ID,
            call_id=CALL_ID,
            action="end",
        )
    )

    assert result["status"] == "ended"
    assert room_manager.calls == [CALL_ID]
    assert "LiveKit room cleanup failed" in caplog.text
