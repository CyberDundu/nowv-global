from fastapi.testclient import TestClient

from app.main import app


def test_security_headers_are_present():
    response = TestClient(app).get("/health")

    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == (
        "strict-origin-when-cross-origin"
    )
    assert response.headers["permissions-policy"] == (
        "camera=(self), microphone=(self), geolocation=()"
    )
