import pytest

from fastapi import HTTPException

from app.api import dependencies
from app.core.config import Settings
from app.services.sessions import SessionRecord


def make_session(user_id):
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)

    return SessionRecord(
        session_id="00000000-0000-0000-0000-000000000001",
        user_id=user_id,
        expires_at=now + timedelta(days=7),
        absolute_expires_at=now + timedelta(days=30),
    )


def test_marketplace_reviewer_is_authorized(monkeypatch):
    config = Settings(
        _env_file=None,
        marketplace_reviewer_ids="NOWV-STAFF001",
    )
    monkeypatch.setattr(dependencies, "settings", config)

    assert dependencies.require_marketplace_reviewer(
        make_session("NOWV-STAFF001")
    ) is None


def test_non_reviewer_is_forbidden(monkeypatch):
    config = Settings(
        _env_file=None,
        marketplace_reviewer_ids="NOWV-STAFF001",
    )
    monkeypatch.setattr(dependencies, "settings", config)

    with pytest.raises(HTTPException) as exc:
        dependencies.require_marketplace_reviewer(
            make_session("NOWV-ORDINARY001")
        )

    assert exc.value.status_code == 403


def test_empty_reviewer_allowlist_denies_everyone(monkeypatch):
    config = Settings(_env_file=None)
    monkeypatch.setattr(dependencies, "settings", config)

    with pytest.raises(HTTPException) as exc:
        dependencies.require_marketplace_reviewer(
            make_session("NOWV-STAFF001")
        )

    assert exc.value.status_code == 403
