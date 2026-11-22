from types import SimpleNamespace

import pytest

from app.repositories.supabase_auth import SupabaseAuthRepository


class FakeRPC:
    def __init__(self, response):
        self.response = response

    def execute(self):
        return SimpleNamespace(data=self.response)


class FakeClient:
    def __init__(self, response):
        self.response = response
        self.function_name = None
        self.parameters = None

    def rpc(self, function_name, parameters):
        self.function_name = function_name
        self.parameters = parameters
        return FakeRPC(self.response)


def test_consume_rate_limit_calls_correct_rpc_with_all_parameters():
    client = FakeClient([{
        "allowed": False,
        "remaining": 0,
        "retry_after_seconds": 42,
        "reset_at": "2026-11-22T22:06:00+00:00",
    }])
    repository = SupabaseAuthRepository(client)

    result = repository.consume_rate_limit(
        scope="auth_login",
        subject_hash="a" * 64,
        max_requests=30,
        window_seconds=60,
    )

    assert client.function_name == "nowv_consume_rate_limit"
    assert client.parameters == {
        "p_scope": "auth_login",
        "p_subject_hash": "a" * 64,
        "p_max_requests": 30,
        "p_window_seconds": 60,
    }
    assert result == {
        "allowed": False,
        "remaining": 0,
        "retry_after_seconds": 42,
        "reset_at": "2026-11-22T22:06:00+00:00",
    }


@pytest.mark.parametrize(
    "response",
    [
        None,
        [],
        [{}, {}],
        ["invalid"],
        [{
            "allowed": "false",
            "remaining": 0,
            "retry_after_seconds": 10,
            "reset_at": None,
        }],
        [{
            "allowed": True,
            "remaining": "29",
            "retry_after_seconds": 0,
            "reset_at": None,
        }],
        [{
            "allowed": True,
            "remaining": 29,
            "retry_after_seconds": "0",
            "reset_at": None,
        }],
        [{
            "allowed": True,
            "remaining": 29,
            "retry_after_seconds": 0,
            "reset_at": 123,
        }],
    ],
)
def test_consume_rate_limit_rejects_invalid_rpc_responses(response):
    repository = SupabaseAuthRepository(FakeClient(response))

    with pytest.raises(RuntimeError, match="Invalid rate-limit response"):
        repository.consume_rate_limit(
            scope="auth_login",
            subject_hash="b" * 64,
            max_requests=30,
            window_seconds=60,
        )
