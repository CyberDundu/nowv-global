from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.main import handle_unexpected_exception


def test_unexpected_exceptions_return_generic_error():
    test_app = FastAPI()
    test_app.add_exception_handler(Exception, handle_unexpected_exception)

    @test_app.get("/failure")
    def fail():
        raise RuntimeError("sensitive database connection detail")

    client = TestClient(test_app, raise_server_exceptions=False)
    response = client.get("/failure")

    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error."}
    assert "sensitive database connection detail" not in response.text
