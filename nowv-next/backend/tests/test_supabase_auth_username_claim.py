from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.repositories.supabase_auth import (
    SupabaseAuthRepository,
    UsernameTakenError,
)


def make_repository(data):
    client = MagicMock()
    query = MagicMock()

    client.table.return_value = query

    for method in ("update", "eq", "is_", "select"):
        getattr(query, method).return_value = query

    query.execute.return_value = SimpleNamespace(data=data)

    return SupabaseAuthRepository(client), client, query


def test_username_claim_updates_only_accounts_without_username():
    repository, client, query = make_repository(
        [{"nowv_id": "NOWV-TEST1234"}]
    )

    repository.claim_username(
        user_id="NOWV-TEST1234",
        username="new_name",
    )

    client.table.assert_called_once_with("nowv_users")
    query.update.assert_called_once_with({"username": "new_name"})
    query.eq.assert_called_once_with("nowv_id", "NOWV-TEST1234")
    query.is_.assert_called_once_with("username", "null")
    query.select.assert_called_once_with("nowv_id")


def test_username_claim_rejects_when_account_already_has_username():
    repository, _, _ = make_repository([])

    with pytest.raises(UsernameTakenError):
        repository.claim_username(
            user_id="NOWV-TEST1234",
            username="new_name",
        )


def test_username_claim_translates_duplicate_database_constraint():
    repository, _, query = make_repository([])

    class DuplicateKeyError(Exception):
        code = "23505"

    query.execute.side_effect = DuplicateKeyError()

    with pytest.raises(UsernameTakenError):
        repository.claim_username(
            user_id="NOWV-TEST1234",
            username="new_name",
        )
