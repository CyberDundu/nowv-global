import pytest

from app.repositories.supabase_auth import SupabaseAuthRepository


class FakeResponse:
    def __init__(self, data):
        self.data = data


class FakeRpc:
    def __init__(self, data):
        self.data = data

    def execute(self):
        return FakeResponse(self.data)


class FakeClient:
    def __init__(self, data):
        self.data = data

    def rpc(self, name, params):
        assert name == "nowv_complete_login_attempt"
        return FakeRpc(self.data)


def make_repository(data):
    return SupabaseAuthRepository(FakeClient(data))


def test_incomplete_login_completion_allows_missing_failure_count():
    repository = make_repository([{
        "completed": False,
        "is_locked": False,
        "failed_attempts": None,
        "locked_until": None,
    }])

    result = repository.complete_login_attempt(
        "missing-reservation",
        succeeded=False,
    )

    assert result["completed"] is False
    assert result["failed_attempts"] is None


def test_completed_login_rejects_missing_failure_count():
    repository = make_repository([{
        "completed": True,
        "is_locked": False,
        "failed_attempts": None,
        "locked_until": None,
    }])

    with pytest.raises(RuntimeError, match="Invalid login completion response"):
        repository.complete_login_attempt(
            "reservation-123",
            succeeded=True,
        )


def test_login_completion_rejects_invalid_failure_count():
    repository = make_repository([{
        "completed": False,
        "is_locked": False,
        "failed_attempts": 1.5,
        "locked_until": None,
    }])

    with pytest.raises(RuntimeError, match="Invalid login completion response"):
        repository.complete_login_attempt(
            "reservation-123",
            succeeded=False,
        )
