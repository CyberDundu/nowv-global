from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import (
    get_calls_service,
    get_current_session,
    require_trusted_origin,
)
from app.main import app
from app.services.calls import (
    CallForbiddenError,
    CallNotFoundError,
    CallStateConflictError,
    InvalidCallInputError,
)


USER_ID = "NOWV-API1234"
OTHER_USER_ID = "NOWV-OTHER001"
CALL_ID = "5ce4a2a8-0c01-4d5a-9c93-6a237e4f0123"
CONVERSATION_ID = "6ce4a2a8-0c01-4d5a-9c93-6a237e4f0456"


class FakeCallsService:
    def __init__(self):
        self.create_calls = []
        self.get_calls = []
        self.transition_calls = []
        self.send_calls = []
        self.list_calls = []
        self.incoming_calls = []
        self.interpret_calls = []
        self.interpret_error = None

        self.create_error = None
        self.get_error = None
        self.transition_error = None
        self.send_error = None
        self.list_error = None
        self.incoming_error = None

        self.create_result = {
            "call_id": CALL_ID,
            "conversation_id": CONVERSATION_ID,
            "caller_id": USER_ID,
            "callee_id": OTHER_USER_ID,
            "status": "ringing",
        }
        self.transition_result = {
            "succeeded": True,
            "status": "accepted",
        }
        self.signal_result = 17
        self.incoming_result = [{
            "call_id": CALL_ID,
            "conversation_id": CONVERSATION_ID,
            "caller_id": OTHER_USER_ID,
            "callee_id": USER_ID,
            "status": "ringing",
        }]
        self.signals_result = [{
            "signal_id": 17,
            "call_id": CALL_ID,
            "sender_id": USER_ID,
            "signal_type": "offer",
            "payload": {"sdp": "v=0"},
        }]

    def interpret_audio_segment(self, **kwargs):
        self.interpret_calls.append(kwargs)
        if self.interpret_error:
            raise self.interpret_error
        return {
            "transcription": "Sannu",
            "translation": "Hello",
            "source_language": "Hausa",
            "target_language": "English",
        }

    def create_call(self, **kwargs):
        self.create_calls.append(kwargs)
        if self.create_error:
            raise self.create_error
        return self.create_result

    def list_incoming_calls(self, **kwargs):
        self.incoming_calls.append(kwargs)
        if self.incoming_error:
            raise self.incoming_error
        return self.incoming_result

    def get_call(self, **kwargs):
        self.get_calls.append(kwargs)
        if self.get_error:
            raise self.get_error
        return self.create_result

    def transition_call(self, **kwargs):
        self.transition_calls.append(kwargs)
        if self.transition_error:
            raise self.transition_error
        return self.transition_result

    def send_signal(self, **kwargs):
        self.send_calls.append(kwargs)
        if self.send_error:
            raise self.send_error
        return self.signal_result

    def list_signals(self, **kwargs):
        self.list_calls.append(kwargs)
        if self.list_error:
            raise self.list_error
        return self.signals_result


@pytest.fixture
def client():
    service = FakeCallsService()
    session = SimpleNamespace(user_id=USER_ID)

    app.dependency_overrides[get_current_session] = lambda: session
    app.dependency_overrides[get_calls_service] = lambda: service
    app.dependency_overrides[require_trusted_origin] = lambda: None

    try:
        with TestClient(app) as test_client:
            yield test_client, service
    finally:
        app.dependency_overrides.clear()


def test_create_call_uses_authenticated_caller(client):
    test_client, service = client

    response = test_client.post(
        "/api/v1/calls",
        json={
            "conversation_id": CONVERSATION_ID,
            "callee_id": OTHER_USER_ID,
        },
    )

    assert response.status_code == 201
    assert response.json()["call"]["call_id"] == CALL_ID
    assert service.create_calls == [{
        "conversation_id": CONVERSATION_ID,
        "caller_id": USER_ID,
        "callee_id": OTHER_USER_ID,
    }]


def test_create_call_rejects_invalid_payload(client):
    test_client, service = client

    response = test_client.post(
        "/api/v1/calls",
        json={
            "conversation_id": "invalid",
            "callee_id": OTHER_USER_ID,
            "caller_id": "ATTACKER-CONTROLLED",
        },
    )

    assert response.status_code == 422
    assert service.create_calls == []


def test_list_incoming_calls_uses_authenticated_callee(client):
    test_client, service = client
    response = test_client.get(
        "/api/v1/calls/incoming",
        params={"limit": 10},
    )

    assert response.status_code == 200
    assert response.json()["calls"][0]["call_id"] == CALL_ID
    assert service.incoming_calls == [{
        "callee_id": USER_ID,
        "limit": 10,
    }]


def test_list_incoming_calls_rejects_limit_above_maximum(client):
    test_client, service = client
    response = test_client.get(
        "/api/v1/calls/incoming",
        params={"limit": 21},
    )

    assert response.status_code == 422
    assert service.incoming_calls == []


def test_get_call_uses_authenticated_user(client):
    test_client, service = client

    response = test_client.get(f"/api/v1/calls/{CALL_ID}")

    assert response.status_code == 200
    assert response.json()["call"]["call_id"] == CALL_ID
    assert service.get_calls == [{
        "call_id": CALL_ID,
        "user_id": USER_ID,
    }]


@pytest.mark.parametrize(
    ("action", "expected_status"),
    [
        ("accept", "accepted"),
        ("reject", "accepted"),
        ("cancel", "accepted"),
        ("end", "accepted"),
    ],
)
def test_call_transition_routes_use_authenticated_user(
    client,
    action,
    expected_status,
):
    test_client, service = client

    response = test_client.post(
        f"/api/v1/calls/{CALL_ID}/{action}"
    )

    assert response.status_code == 200
    assert response.json()["result"]["status"] == expected_status
    assert service.transition_calls == [{
        "call_id": CALL_ID,
        "actor_id": USER_ID,
        "action": action,
    }]


def test_send_signal_uses_authenticated_sender(client):
    test_client, service = client

    response = test_client.post(
        f"/api/v1/calls/{CALL_ID}/signals",
        json={
            "signal_type": "offer",
            "payload": {"sdp": "v=0"},
        },
    )

    assert response.status_code == 201
    assert response.json() == {"signal_id": 17}
    assert service.send_calls == [{
        "call_id": CALL_ID,
        "sender_id": USER_ID,
        "signal_type": "offer",
        "payload": {"sdp": "v=0"},
    }]


def test_send_signal_returns_gone_for_expired_call(client):
    test_client, service = client
    service.signal_result = None

    response = test_client.post(
        f"/api/v1/calls/{CALL_ID}/signals",
        json={
            "signal_type": "offer",
            "payload": {"sdp": "v=0"},
        },
    )

    assert response.status_code == 410


def test_send_signal_rejects_invalid_payload(client):
    test_client, service = client
    service.send_error = InvalidCallInputError(
        "Invalid session description."
    )

    response = test_client.post(
        f"/api/v1/calls/{CALL_ID}/signals",
        json={
            "signal_type": "offer",
            "payload": {},
        },
    )

    assert response.status_code == 422
    assert len(service.send_calls) == 1


def test_list_signals_uses_authenticated_recipient_and_cursor(client):
    test_client, service = client

    response = test_client.get(
        f"/api/v1/calls/{CALL_ID}/signals",
        params={"after_signal_id": 12},
    )

    assert response.status_code == 200
    assert response.json()["signals"][0]["signal_id"] == 17
    assert service.list_calls == [{
        "call_id": CALL_ID,
        "recipient_id": USER_ID,
        "after_signal_id": 12,
    }]


def test_list_signals_rejects_negative_cursor(client):
    test_client, service = client

    response = test_client.get(
        f"/api/v1/calls/{CALL_ID}/signals",
        params={"after_signal_id": -1},
    )

    assert response.status_code == 422
    assert service.list_calls == []


@pytest.mark.parametrize(
    ("error", "expected_status"),
    [
        (InvalidCallInputError("invalid"), 422),
        (CallNotFoundError("missing"), 404),
        (CallForbiddenError("forbidden"), 403),
        (CallStateConflictError("conflict"), 409),
        (RuntimeError("database unavailable"), 503),
    ],
)
def test_call_errors_map_to_safe_http_responses(
    client,
    error,
    expected_status,
):
    test_client, service = client
    service.get_error = error

    response = test_client.get(f"/api/v1/calls/{CALL_ID}")

    assert response.status_code == expected_status
    if expected_status in (403, 404, 409, 503):
        assert "Traceback" not in response.text


def test_calls_require_authenticated_session():
    app.dependency_overrides.clear()

    try:
        with TestClient(app) as test_client:
            response = test_client.get(
                f"/api/v1/calls/{CALL_ID}"
            )
        assert response.status_code == 401
    finally:
        app.dependency_overrides.clear()


def test_call_creation_requires_trusted_origin():
    service = FakeCallsService()
    app.dependency_overrides.clear()
    app.dependency_overrides[get_current_session] = (
        lambda: SimpleNamespace(user_id=USER_ID)
    )
    app.dependency_overrides[get_calls_service] = lambda: service

    try:
        with TestClient(app) as test_client:
            response = test_client.post(
                "/api/v1/calls",
                json={
                    "conversation_id": CONVERSATION_ID,
                    "callee_id": OTHER_USER_ID,
                },
            )
        assert response.status_code == 403
        assert service.create_calls == []
    finally:
        app.dependency_overrides.clear()



def test_interpret_audio_uses_authenticated_speaker_and_uploaded_audio(client):
    test_client, service = client
    response = test_client.post(
        f"/api/v1/calls/{CALL_ID}/interpret",
        files={"audio": ("segment.webm", b"short-audio", "audio/webm")},
    )
    assert response.status_code == 200
    assert response.json()["translation"] == "Hello"
    assert service.interpret_calls == [{
        "call_id": CALL_ID,
        "speaker_id": USER_ID,
        "audio_bytes": b"short-audio",
        "mime_type": "audio/webm",
    }]


def test_interpret_audio_maps_invalid_input_to_422(client):
    test_client, service = client
    service.interpret_error = InvalidCallInputError("Unsupported audio format.")
    response = test_client.post(
        f"/api/v1/calls/{CALL_ID}/interpret",
        files={
            "audio": ("segment.bin", b"bad", "application/octet-stream")
        },
    )
    assert response.status_code == 422
