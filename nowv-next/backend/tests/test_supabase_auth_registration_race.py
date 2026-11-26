from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.repositories.supabase_auth import (
    SupabaseAuthRepository,
    UsernameTakenError,
)


class DuplicateKeyError(Exception):
    code = "23505"


def make_repository():
    client = MagicMock()
    query = MagicMock()
    client.table.return_value = query
    query.insert.return_value = query
    return SupabaseAuthRepository(client), query


def registration_data():
    return {
        "username": "yahya_01",
        "email": "yahya_01@example.com",
        "display_name": "Yahya",
        "preferred_lang": "English",
        "password_hash": "test-only-hash",
    }


def test_registration_concurrent_username_conflict():
    repository, query = make_repository()
    query.execute.side_effect = DuplicateKeyError()
    repository.username_exists = MagicMock(return_value=True)

    with pytest.raises(UsernameTakenError):
        repository.create_user(**registration_data())

    repository.username_exists.assert_called_once_with("yahya_01")
    assert query.execute.call_count == 1


def test_registration_retries_when_generated_nowv_id_collides():
    repository, query = make_repository()
    expected_user = {"nowv_id": "NOWV-TEST1234"}

    query.execute.side_effect = [
        DuplicateKeyError(),
        SimpleNamespace(data=[expected_user]),
    ]
    repository.username_exists = MagicMock(return_value=False)
    repository.email_exists = MagicMock(return_value=False)

    result = repository.create_user(**registration_data())

    assert result == expected_user
    assert query.execute.call_count == 2
    repository.username_exists.assert_called_once_with("yahya_01")


def test_registration_propagates_unexpected_database_errors():
    repository, query = make_repository()
    repository.username_exists = MagicMock(return_value=False)
    query.execute.side_effect = RuntimeError("Database unavailable")

    with pytest.raises(RuntimeError, match="Database unavailable"):
        repository.create_user(**registration_data())

    repository.username_exists.assert_not_called()
