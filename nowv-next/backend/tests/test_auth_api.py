from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import (
    get_auth_service,
    get_email_verification_service,
    get_current_session,
    get_session_service,
    get_rate_limit_service,
    require_trusted_origin,
)
from app.core.config import settings
import app.core.security as security
from app.main import app
from app.services.auth import AuthService
from app.services.sessions import CreatedSession, SessionRecord
from app.services.rate_limits import RateLimitDecision


class FakeRepository:
    def __init__(self):
        self.users = {}
        self.reservations = set()
        self.admission_response = None
        self.completion_response = None

    def username_exists(self, username):
        return any(
            u.get("username") == username for u in self.users.values()
        )

    def email_exists(self, email):
        return any(
            u.get("email", "").lower() == email.lower()
            for u in self.users.values()
        )

    def create_user(self, **kwargs):
        user = {"nowv_id": "NOWV-API1234", **kwargs}
        user.setdefault("email_verified_at", None)
        self.users[user["nowv_id"]] = user
        return user

    def get_user_by_id(self, user_id):
        return self.users.get(user_id)

    def get_user_by_identifier(self, identifier):
        for user in self.users.values():
            if user["nowv_id"] == identifier:
                return user
            if user.get("username") == identifier:
                return user
            if user.get("email", "").lower() == identifier.lower():
                return user
        return None

    def update_password_hash(self, **kwargs):
        pass

    def claim_username(self, *, user_id, username):
        self.users[user_id]["username"] = username

    def update_profile(self, *, user_id, display_name, preferred_lang):
        self.users[user_id]["display_name"] = display_name
        self.users[user_id]["preferred_lang"] = preferred_lang

    def is_login_locked(self, key):
        return False

    def record_failed_login(self, key):
        pass

    def reset_login_attempts(self, key):
        pass

    def reserve_login_attempt(self, key):
        if self.admission_response is not None:
            return self.admission_response
        reservation_id = f"api-reservation-{len(self.reservations) + 1}"
        self.reservations.add(reservation_id)
        return {
            "admitted": True,
            "is_locked": False,
            "reservation_id": reservation_id,
            "retry_after_seconds": 0,
        }

    def complete_login_attempt(self, reservation_id, *, succeeded):
        if self.completion_response is not None:
            return self.completion_response
        if reservation_id not in self.reservations:
            return {
                "completed": False,
                "is_locked": False,
                "failed_attempts": 0,
                "locked_until": None,
            }
        self.reservations.remove(reservation_id)
        return {
            "completed": True,
            "is_locked": False,
            "failed_attempts": 0,
            "locked_until": None,
        }

    def release_login_attempt(self, reservation_id):
        if reservation_id not in self.reservations:
            return False
        self.reservations.remove(reservation_id)
        return True


class FakeSessions:
    def __init__(self):
        self.revoked_tokens = []
        self.revoked_users = []

    def create_session(self, user_id, **kwargs):
        now = datetime.now(timezone.utc)
        return CreatedSession(
            session_id="00000000-0000-0000-0000-000000000001",
            token="test-session-token",
            expires_at=now + timedelta(days=7),
            absolute_expires_at=now + timedelta(days=30),
        )

    def authenticate_session(self, token):
        if token != "test-session-token":
            return None
        now = datetime.now(timezone.utc)
        return SessionRecord(
            session_id="00000000-0000-0000-0000-000000000001",
            user_id="NOWV-API1234",
            expires_at=now + timedelta(days=7),
            absolute_expires_at=now + timedelta(days=30),
        )

    def revoke_current_session(self, token):
        self.revoked_tokens.append(token)
        return True

    def revoke_all_sessions(self, user_id):
        self.revoked_users.append(user_id)
        return 2


class FakeVerificationService:
    def __init__(self):
        self.sent_to = []
        self.resent = []
        self.verified_tokens = []

    def send_for_user(self, user):
        self.sent_to.append(user["email"])

    def resend(self, email):
        self.resent.append(email)

    def verify(self, token):
        self.verified_tokens.append(token)
        return "NOWV-API1234"


class FakeRateLimiter:
    def __init__(self):
        self.blocked_scopes = set()
        self.calls = []

    def check(self, *, scope, client_host):
        self.calls.append({
            "scope": scope,
            "client_host": client_host,
        })
        if scope in self.blocked_scopes:
            return RateLimitDecision(
                allowed=False,
                remaining=0,
                retry_after_seconds=37,
                reset_at=None,
            )
        return RateLimitDecision(
            allowed=True,
            remaining=10,
            retry_after_seconds=0,
            reset_at=None,
        )

    def check_subject(self, *, scope, subject):
        self.calls.append({
            "scope": scope,
            "subject": subject,
        })
        if scope in self.blocked_scopes:
            return RateLimitDecision(
                allowed=False,
                remaining=0,
                retry_after_seconds=37,
                reset_at=None,
            )
        return RateLimitDecision(
            allowed=True,
            remaining=10,
            retry_after_seconds=0,
            reset_at=None,
        )


@pytest.fixture
def client():
    repository = FakeRepository()
    sessions = FakeSessions()
    rate_limiter = FakeRateLimiter()
    auth = AuthService(repository)
    verification = FakeVerificationService()
    repository.verification = verification
    app.dependency_overrides[get_email_verification_service] = (
        lambda: verification
    )

    app.dependency_overrides[get_auth_service] = lambda: auth
    app.dependency_overrides[get_session_service] = lambda: sessions
    app.dependency_overrides[get_rate_limit_service] = lambda: rate_limiter
    app.dependency_overrides[get_current_session] = (
        lambda: sessions.authenticate_session("test-session-token")
    )
    app.dependency_overrides[require_trusted_origin] = lambda: None

    with TestClient(app, client=("192.0.2.55", 12345)) as test_client:
        yield test_client, repository, sessions, rate_limiter

    app.dependency_overrides.clear()


def test_register_creates_account_and_sends_verification_email(client):
    test_client, repository, _, _ = client

    response = test_client.post(
        "/api/v1/auth/register",
        json={
            "username": "yahya_api",
            "email": "yahya_api@example.com",
            "display_name": "Yahya",
            "preferred_lang": "English",
            "password": "StrongPassword123!",
        },
    )

    assert response.status_code == 201
    assert response.json()["email"] == "yahya_api@example.com"
    assert "verification link" in response.json()["message"].lower()
    assert "set-cookie" not in response.headers
    assert repository.users["NOWV-API1234"]["email"] == "yahya_api@example.com"
    assert repository.verification.sent_to == ["yahya_api@example.com"]


def test_login_accepts_username_after_email_verification(client):
    test_client, repository, _, _ = client

    test_client.post(
        "/api/v1/auth/register",
        json={
            "username": "yahya_api",
            "email": "yahya_api@example.com",
            "display_name": "Yahya",
            "preferred_lang": "English",
            "password": "StrongPassword123!",
        },
    )

    repository.users["NOWV-API1234"]["email_verified_at"] = (
        datetime.now(timezone.utc).isoformat()
    )

    response = test_client.post(
        "/api/v1/auth/login",
        json={
            "identifier": "yahya_api",
            "password": "StrongPassword123!",
        },
    )

    assert response.status_code == 200
    assert response.json()["user"]["username"] == "yahya_api"


def test_current_user_returns_authenticated_account(client):
    test_client, repository, _, _ = client

    repository.users["NOWV-API1234"] = {
        "nowv_id": "NOWV-API1234",
        "username": "yahya_api",
        "display_name": "Yahya",
        "preferred_lang": "English",
        "password_hash": "test-only-hash",
    }

    test_client.cookies.set(
        settings.session_cookie_name,
        "test-session-token",
    )
    response = test_client.get("/api/v1/auth/me")

    assert response.status_code == 200
    assert response.json()["user"]["username"] == "yahya_api"
    assert "nowv_id" not in response.json()["user"]
    assert "password_hash" not in response.json()["user"]


def test_update_profile_updates_authenticated_user(client):
    test_client, repository, _, _ = client
    repository.users["NOWV-API1234"] = {
        "nowv_id": "NOWV-API1234",
        "username": "yahya_api",
        "display_name": "Old Name",
        "preferred_lang": "English",
        "password_hash": "test-only-hash",
    }
    test_client.cookies.set(
        settings.session_cookie_name,
        "test-session-token",
    )

    response = test_client.patch(
        "/api/v1/auth/profile",
        json={
            "display_name": "New Name",
            "preferred_lang": "French",
        },
    )

    assert response.status_code == 200
    assert response.json()["user"] == {
        "username": "yahya_api",
        "display_name": "New Name",
        "preferred_lang": "French",
    }
    assert repository.users["NOWV-API1234"]["username"] == "yahya_api"


@pytest.mark.parametrize(
    "payload",
    [
        {"display_name": "A", "preferred_lang": "English"},
        {"display_name": "Valid Name", "preferred_lang": "E"},
        {"display_name": "  ", "preferred_lang": "English"},
        {
            "display_name": "Valid Name",
            "preferred_lang": "English",
            "username": "another_user",
        },
        {
            "display_name": "Valid Name",
            "preferred_lang": "English",
            "user_id": "NOWV-OTHER",
        },
    ],
)
def test_update_profile_rejects_invalid_or_extra_fields(client, payload):
    test_client, _, _, _ = client

    response = test_client.patch(
        "/api/v1/auth/profile",
        json=payload,
    )

    assert response.status_code == 422


def test_logout_revokes_current_cookie_session(client):
    test_client, _, sessions, _ = client

    test_client.cookies.set(
        settings.session_cookie_name,
        "test-session-token",
    )
    response = test_client.post("/api/v1/auth/logout")

    assert response.status_code == 200
    assert sessions.revoked_tokens == ["test-session-token"]
    assert settings.session_cookie_name in response.headers["set-cookie"]


def test_logout_all_uses_authenticated_user_id(client):
    test_client, _, sessions, _ = client

    response = test_client.post("/api/v1/auth/logout-all")

    assert response.status_code == 200
    assert response.json()["revoked_sessions"] == 2
    assert sessions.revoked_users == ["NOWV-API1234"]


def test_login_rejects_wrong_password(client):
    test_client, _, _, _ = client

    test_client.post(
        "/api/v1/auth/register",
        json={
            "username": "yahya_api",
            "email": "yahya_api@example.com",
            "display_name": "Yahya",
            "preferred_lang": "English",
            "password": "StrongPassword123!",
        },
    )

    response = test_client.post(
        "/api/v1/auth/login",
        json={
            "identifier": "yahya_api",
            "password": "WrongPassword123!",
        },
    )

    assert response.status_code == 401




def test_login_rate_limit_ignores_untrusted_forwarded_ip_headers(client):
    test_client, _, _, rate_limiter = client

    response = test_client.post(
        "/api/v1/auth/login",
        json={
            "identifier": "unknown_user",
            "password": "WrongPassword123!",
        },
        headers={
            "X-Forwarded-For": "203.0.113.77",
            "Forwarded": "for=203.0.113.88;proto=https;host=attacker.example",
        },
    )

    assert response.status_code == 401
    assert rate_limiter.calls == [{
        "scope": "auth_login",
        "client_host": "192.0.2.55",
    }]


def test_login_returns_503_when_password_capacity_is_exhausted(client, monkeypatch):
    monkeypatch.setattr(security, "PASSWORD_SLOT_WAIT_SECONDS", 0)
    test_client, _, _, _ = client
    acquired = 0

    try:
        for _ in range(security.PASSWORD_HASH_CONCURRENCY):
            assert security._password_slots.acquire(blocking=False)
            acquired += 1

        response = test_client.post(
            "/api/v1/auth/login",
            json={
                "identifier": "unknown_user",
                "password": "WrongPassword123!",
            },
        )

        assert response.status_code == 503
        assert response.headers["retry-after"] == "1"
        assert response.json() == {
            "detail": "Authentication is temporarily busy. Try again shortly."
        }
    finally:
        for _ in range(acquired):
            security._password_slots.release()

def test_login_admission_limit_returns_429_and_retry_after(client):
    test_client, repository, _, _ = client
    repository.admission_response = {
        "admitted": False,
        "is_locked": False,
        "reservation_id": None,
        "retry_after_seconds": 7,
    }

    response = test_client.post(
        "/api/v1/auth/login",
        json={
            "identifier": "unknown_user",
            "password": "WrongPassword123!",
        },
    )

    assert response.status_code == 429
    assert response.headers["retry-after"] == "7"
    assert response.json()["detail"] == (
        "Login capacity is temporarily limited. Try again shortly."
    )


def test_login_reservation_completion_failure_returns_503(client):
    test_client, repository, _, _ = client
    repository.completion_response = {
        "completed": False,
        "is_locked": False,
        "failed_attempts": 0,
        "locked_until": None,
    }

    response = test_client.post(
        "/api/v1/auth/login",
        json={
            "identifier": "unknown_user",
            "password": "WrongPassword123!",
        },
    )

    assert response.status_code == 503
    assert response.headers["retry-after"] == "1"
    assert response.json()["detail"] == (
        "Login is temporarily unavailable. Please try again."
    )


def test_login_rate_limit_returns_429_and_retry_after(client):
    test_client, _, _, rate_limiter = client
    rate_limiter.blocked_scopes.add("auth_login")

    response = test_client.post(
        "/api/v1/auth/login",
        json={
            "identifier": "yahya_api",
            "password": "StrongPassword123!",
        },
    )

    assert response.status_code == 429
    assert response.headers["retry-after"] == "37"


def test_register_rate_limit_returns_429_and_retry_after(client):
    test_client, _, _, rate_limiter = client
    rate_limiter.blocked_scopes.add("auth_register")

    response = test_client.post(
        "/api/v1/auth/register",
        json={
            "username": "yahya_api",
            "email": "yahya_api@example.com",
            "display_name": "Yahya",
            "preferred_lang": "English",
            "password": "StrongPassword123!",
        },
    )

    assert response.status_code == 429
    assert response.headers["retry-after"] == "37"
