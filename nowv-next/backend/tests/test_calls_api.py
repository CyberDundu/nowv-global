from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import (
    get_calling_service,
    get_current_session,
    require_trusted_origin,
)
from app.main import app
from app.services.calling import (
    CallConflictError,
    CallNotFoundError,
    CallServiceUnavailableError,
    CallingConfigurationError,
    InvalidCallRequestError,
    InvalidCallTokenInputError,
)


USER_ID = "NOWV-API1234"
OTHER_USER_ID = "NOWV-OTHER001"
CALL_ID = "11111111-1111-4111-8111-111111111111"
CONVERSATION_ID = "22222222-2222-4222-8222-222222222222"


def make_call(**overrides):
    result = {
        "call_id": CALL_ID,
        "conversation_id": CONVERSATION_ID,
        "caller_id": USER_ID,
        "recipient_id": OTHER_USER_ID,
        "call_type": "voice",
        "status": "ringing",
    }
    result.update(overrides)
    return result


class FakeCallingService:
    def __init__(self):
        self.create_calls = []
        self.incoming_calls = []
        self.conversation_history_calls = []
        self.get_calls = []
        self.token_calls = []
        self.transition_calls = []
        self.errors = {}
        self.call = make_call()
        self.incoming_result = [self.call]
        self.token_result = {
            "server_url": "wss://livekit.example.test",
            "token": "test-token",
            "room_name": f"nowv-call-{CALL_ID}",
        }

    def _raise_if_error(self, action):
        error = self.errors.get(action)
        if error:
            raise error

    def create_call(self, **kwargs):
        self.create_calls.append(kwargs)
        self._raise_if_error("create")
        return self.call

    def list_incoming_calls(self, **kwargs):
        self.incoming_calls.append(kwargs)
        self._raise_if_error("incoming")
        return self.incoming_result

    def list_conversation_calls(self, **kwargs):
        self.conversation_history_calls.append(kwargs)
        self._raise_if_error("conversation_history")
        return [self.call]

    def get_call(self, **kwargs):
        self.get_calls.append(kwargs)
        self._raise_if_error("get")
        return self.call

    def issue_token(self, **kwargs):
        self.token_calls.append(kwargs)
        self._raise_if_error("token")
        return self.token_result

    async def transition_call(self, **kwargs):
        self.transition_calls.append(kwargs)
        self._raise_if_error(kwargs["action"])
        return make_call(status={
            "accept": "accepted",
            "reject": "rejected",
            "cancel": "cancelled",
            "end": "ended",
        }[kwargs["action"]])


@pytest.fixture
def client():
    service = FakeCallingService()
    session = SimpleNamespace(user_id=USER_ID)

    app.dependency_overrides[get_current_session] = lambda: session
    app.dependency_overrides[get_calling_service] = lambda: service
    app.dependency_overrides[require_trusted_origin] = lambda: None

    with TestClient(app) as test_client:
        yield test_client, service

    app.dependency_overrides.clear()


def test_create_call_uses_authenticated_user_and_returns_201(client):
    test_client, service = client

    response = test_client.post(
        "/api/v1/calls",
        json={
            "conversation_id": CONVERSATION_ID,
            "call_type": "voice",
        },
    )

    assert response.status_code == 201
    assert response.json()["call"]["call_id"] == CALL_ID
    assert service.create_calls == [{
        "current_user_id": USER_ID,
        "conversation_id": CONVERSATION_ID,
        "call_type": "voice",
    }]


@pytest.mark.parametrize(
    "payload",
    [
        {"conversation_id": "invalid", "call_type": "voice"},
        {"conversation_id": CONVERSATION_ID, "call_type": "audio"},
        {
            "conversation_id": CONVERSATION_ID,
            "call_type": "voice",
            "unexpected": True,
        },
    ],
)
def test_create_call_rejects_invalid_payload(client, payload):
    test_client, service = client

    response = test_client.post("/api/v1/calls", json=payload)

    assert response.status_code == 422
    assert service.create_calls == []


def test_list_incoming_calls_uses_authenticated_user(client):
    test_client, service = client

    response = test_client.get("/api/v1/calls/incoming")

    assert response.status_code == 200
    assert response.json()["calls"][0]["call_id"] == CALL_ID
    assert service.incoming_calls == [{"current_user_id": USER_ID}]


def test_list_conversation_calls_uses_authenticated_user(client):
    test_client, service = client

    response = test_client.get(
        f"/api/v1/calls/conversations/{CONVERSATION_ID}"
    )

    assert response.status_code == 200
    assert response.json()["calls"][0]["call_id"] == CALL_ID
    assert service.conversation_history_calls == [{
        "current_user_id": USER_ID,
        "conversation_id": CONVERSATION_ID,
    }]


def test_list_conversation_calls_rejects_invalid_conversation_id(client):
    test_client, service = client

    response = test_client.get("/api/v1/calls/conversations/invalid")

    assert response.status_code == 422
    assert service.conversation_history_calls == []


def test_get_call_uses_authenticated_user(client):
    test_client, service = client

    response = test_client.get(f"/api/v1/calls/{CALL_ID}")

    assert response.status_code == 200
    assert response.json()["call"]["call_id"] == CALL_ID
    assert service.get_calls == [{
        "current_user_id": USER_ID,
        "call_id": CALL_ID,
    }]


def test_issue_token_uses_authenticated_user(client):
    test_client, service = client

    response = test_client.post(f"/api/v1/calls/{CALL_ID}/token")

    assert response.status_code == 200
    assert response.json()["access"]["token"] == "test-token"
    assert service.token_calls == [{
        "current_user_id": USER_ID,
        "call_id": CALL_ID,
    }]


@pytest.mark.parametrize(
    ("action", "expected_status"),
    [
        ("accept", "accepted"),
        ("reject", "rejected"),
        ("cancel", "cancelled"),
        ("end", "ended"),
    ],
)
def test_transition_endpoints_use_authenticated_user(
    client, action, expected_status
):
    test_client, service = client

    response = test_client.post(f"/api/v1/calls/{CALL_ID}/{action}")

    assert response.status_code == 200
    assert response.json()["call"]["status"] == expected_status
    assert service.transition_calls == [{
        "current_user_id": USER_ID,
        "call_id": CALL_ID,
        "action": action,
    }]


@pytest.mark.parametrize(
    ("error", "expected_status"),
    [
        (InvalidCallRequestError("Invalid request."), 422),
        (InvalidCallTokenInputError("Invalid token input."), 422),
        (CallNotFoundError("Not found."), 404),
        (CallConflictError("Call conflict."), 409),
        (CallingConfigurationError("Not configured."), 503),
        (CallServiceUnavailableError("Unavailable."), 503),
    ],
)
def test_create_call_maps_service_errors(client, error, expected_status):
    test_client, service = client
    service.errors["create"] = error

    response = test_client.post(
        "/api/v1/calls",
        json={
            "conversation_id": CONVERSATION_ID,
            "call_type": "voice",
        },
    )

    assert response.status_code == expected_status


@pytest.mark.parametrize(
    ("action", "error", "expected_status"),
    [
        ("accept", CallNotFoundError("Not found."), 404),
        ("reject", CallConflictError("Conflict."), 409),
        ("cancel", InvalidCallRequestError("Invalid."), 422),
        ("end", CallServiceUnavailableError("Unavailable."), 503),
    ],
)
def test_transition_endpoints_map_service_errors(
    client, action, error, expected_status
):
    test_client, service = client
    service.errors[action] = error

    response = test_client.post(f"/api/v1/calls/{CALL_ID}/{action}")

    assert response.status_code == expected_status


def test_token_endpoint_maps_unconfigured_livekit_to_503(client):
    test_client, service = client
    service.errors["token"] = CallingConfigurationError("Not configured.")

    response = test_client.post(f"/api/v1/calls/{CALL_ID}/token")

    assert response.status_code == 503
    assert response.json()["detail"] == (
        "Calling service is temporarily unavailable."
    )


def test_mutating_endpoint_rejects_untrusted_origin(client):
    test_client, service = client
    app.dependency_overrides.pop(require_trusted_origin)

    response = test_client.post(
        "/api/v1/calls",
        json={
            "conversation_id": CONVERSATION_ID,
            "call_type": "voice",
        },
    )

    assert response.status_code == 403
    assert service.create_calls == []
