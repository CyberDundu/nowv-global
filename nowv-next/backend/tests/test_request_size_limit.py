from fastapi.testclient import TestClient

from app.main import app


def test_request_within_size_limit_is_processed():
    response = TestClient(app).get("/health")
    assert response.status_code == 200


def test_oversized_request_is_rejected():
    response = TestClient(app).post(
        "/health",
        content=b"x" * (64 * 1024 + 1),
    )
    assert response.status_code == 413
    assert response.json()["detail"] == "Request body too large."


def test_voice_upload_route_has_a_separate_body_limit():
    conversation_id = "5ce4a2a8-0c01-4d5a-9c93-6a237e4f0123"
    response = TestClient(app).post(
        f"/api/v1/messaging/conversations/{conversation_id}/voice",
        content=b"x" * (64 * 1024 + 1),
    )
    # The route may not exist yet, but middleware must not reject this size.
    assert response.status_code != 413


def test_oversized_chunked_request_is_rejected():
    chunks = iter([b"x" * 40_000, b"y" * 30_000])
    response = TestClient(app).post("/health", content=chunks)
    assert response.status_code == 413



def test_interpret_audio_route_has_a_separate_body_limit():
    call_id = "5ce4a2a8-0c01-4d5a-9c93-6a237e4f0123"
    response = TestClient(app).post(
        f"/api/v1/calls/{call_id}/interpret",
        content=b"x" * (64 * 1024 + 1),
    )
    assert response.status_code != 413
