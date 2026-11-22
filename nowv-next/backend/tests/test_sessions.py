from datetime import datetime, timedelta, timezone

import pytest

from app.core.security import hash_session_token
from app.services.sessions import SessionRecord, SessionService


START = datetime(2026, 11, 21, 12, 0, tzinfo=timezone.utc)


class FakeSessionRepository:
    """In-memory repository for testing the session service contract."""

    def __init__(self):
        self.sessions = {}
        self.next_id = 1

    def create_session(self, **data):
        session_id = str(self.next_id)
        self.next_id += 1

        self.sessions[data["token_hash"]] = {
            **data,
            "session_id": session_id,
            "revoked_at": None,
            "last_seen_at": data["created_at"],
        }

        return session_id

    def authenticate_and_renew(
        self, *, token_hash, now, inactivity_timeout
    ):
        session = self.sessions.get(token_hash)

        if session is None:
            return None

        if session["revoked_at"] is not None:
            return None

        if session["expires_at"] <= now:
            return None

        if session["absolute_expires_at"] <= now:
            return None

        session["last_seen_at"] = now
        session["expires_at"] = min(
            now + inactivity_timeout,
            session["absolute_expires_at"],
        )

        return SessionRecord(
            session_id=session["session_id"],
            user_id=session["user_id"],
            expires_at=session["expires_at"],
            absolute_expires_at=session["absolute_expires_at"],
        )

    def revoke_session(self, *, token_hash, revoked_at):
        session = self.sessions.get(token_hash)

        if session is None or session["revoked_at"] is not None:
            return False

        session["revoked_at"] = revoked_at
        return True

    def revoke_all_sessions(self, *, user_id, revoked_at):
        count = 0

        for session in self.sessions.values():
            if (
                session["user_id"] == user_id
                and session["revoked_at"] is None
            ):
                session["revoked_at"] = revoked_at
                count += 1

        return count


def make_service(repository=None, clock=None):
    return SessionService(
        repository or FakeSessionRepository(),
        inactivity_timeout=timedelta(days=7),
        absolute_lifetime=timedelta(days=30),
        clock=clock or (lambda: START),
    )


def test_session_creation_stores_only_token_hash():
    repository = FakeSessionRepository()
    service = make_service(repository)

    created = service.create_session(
        "NOWV-TEST001",
        device_name="MacBook",
    )

    stored = repository.sessions[hash_session_token(created.token)]

    assert created.token
    assert stored["token_hash"] == hash_session_token(created.token)
    assert created.token not in stored.values()
    assert stored["user_id"] == "NOWV-TEST001"
    assert created.expires_at == START + timedelta(days=7)
    assert created.absolute_expires_at == START + timedelta(days=30)


def test_two_devices_receive_independent_sessions():
    repository = FakeSessionRepository()
    service = make_service(repository)

    macbook = service.create_session("NOWV-TEST001", device_name="MacBook")
    iphone = service.create_session("NOWV-TEST001", device_name="iPhone")

    assert macbook.session_id != iphone.session_id
    assert macbook.token != iphone.token
    assert len(repository.sessions) == 2


def test_authentication_renews_inactivity_expiry():
    repository = FakeSessionRepository()
    service = make_service(repository)

    created = service.create_session("NOWV-TEST001")
    later = START + timedelta(days=2)

    service.clock = lambda: later
    authenticated = service.authenticate_session(created.token)

    assert authenticated is not None
    assert authenticated.expires_at == later + timedelta(days=7)


def test_renewal_never_exceeds_absolute_expiry():
    repository = FakeSessionRepository()
    service = make_service(repository)

    created = service.create_session("NOWV-TEST001")

    # Simulate previous successful activity keeping the session alive.
    stored = repository.sessions[hash_session_token(created.token)]
    stored["expires_at"] = created.absolute_expires_at

    near_absolute_expiry = START + timedelta(days=29)
    service.clock = lambda: near_absolute_expiry

    authenticated = service.authenticate_session(created.token)

    assert authenticated is not None
    assert authenticated.expires_at == created.absolute_expires_at


def test_expired_session_is_rejected():
    repository = FakeSessionRepository()
    service = make_service(repository)

    created = service.create_session("NOWV-TEST001")
    service.clock = lambda: START + timedelta(days=7)

    assert service.authenticate_session(created.token) is None


def test_unknown_token_is_rejected():
    service = make_service()

    assert service.authenticate_session("unknown-token") is None


def test_revoked_session_cannot_authenticate():
    repository = FakeSessionRepository()
    service = make_service(repository)

    created = service.create_session("NOWV-TEST001")

    assert service.revoke_current_session(created.token)
    assert service.authenticate_session(created.token) is None


def test_logout_revokes_only_current_device():
    repository = FakeSessionRepository()
    service = make_service(repository)

    macbook = service.create_session("NOWV-TEST001")
    iphone = service.create_session("NOWV-TEST001")

    assert service.revoke_current_session(macbook.token)
    assert service.authenticate_session(macbook.token) is None
    assert service.authenticate_session(iphone.token) is not None


def test_revoke_all_sessions_for_account():
    repository = FakeSessionRepository()
    service = make_service(repository)

    service.create_session("NOWV-TEST001")
    service.create_session("NOWV-TEST001")
    other_user = service.create_session("NOWV-TEST002")

    assert service.revoke_all_sessions("NOWV-TEST001") == 2
    assert service.authenticate_session(other_user.token) is not None


def test_session_metadata_is_trimmed_and_limited():
    repository = FakeSessionRepository()
    service = make_service(repository)

    service.create_session(
        "NOWV-TEST001",
        device_name="  " + "A" * 150 + "  ",
        user_agent="  Test Browser  ",
    )

    stored = next(iter(repository.sessions.values()))

    assert len(stored["device_name"]) == 120
    assert stored["user_agent"] == "Test Browser"


def test_session_service_rejects_invalid_lifetimes():
    repository = FakeSessionRepository()

    with pytest.raises(ValueError):
        SessionService(
            repository,
            inactivity_timeout=timedelta(0),
            absolute_lifetime=timedelta(days=30),
        )

    with pytest.raises(ValueError):
        SessionService(
            repository,
            inactivity_timeout=timedelta(days=31),
            absolute_lifetime=timedelta(days=30),
        )


def test_session_service_rejects_naive_clock():
    service = make_service(
        clock=lambda: datetime(2026, 11, 21, 12, 0)
    )

    with pytest.raises(ValueError):
        service.create_session("NOWV-TEST001")


def test_empty_token_cannot_revoke_session():
    service = make_service()

    assert service.revoke_current_session("") is False
