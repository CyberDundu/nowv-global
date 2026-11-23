import pytest

from app.core.security import hash_password
import app.services.auth as auth_module
from app.services.auth import (
    AuthService,
    InvalidCredentialsError,
    InvalidRegistrationError,
    LoginLockedError,
    UsernameUnavailableError,
)


class FakeAuthRepository:
    def __init__(self):
        self.users = {}
        self.attempts = {}
        self.password_updates = []

    def get_user_by_identifier(self, identifier):
        for user in self.users.values():
            if user["nowv_id"] == identifier:
                return user
            if user.get("username") == identifier:
                return user
        return None

    def get_user_by_id(self, user_id):
        return self.users.get(user_id)

    def username_exists(self, username):
        return any(
            user.get("username") == username
            for user in self.users.values()
        )

    def create_user(self, **kwargs):
        user_id = "NOWV-TEST1234"
        user = {"nowv_id": user_id, **kwargs}
        self.users[user_id] = user
        return user

    def update_password_hash(self, **kwargs):
        self.password_updates.append(kwargs)
        self.users[kwargs["user_id"]]["password_hash"] = kwargs["new_hash"]

    def claim_username(self, *, user_id, username):
        if self.username_exists(username):
            from app.repositories.supabase_auth import UsernameTakenError
            raise UsernameTakenError()
        self.users[user_id]["username"] = username

    def is_login_locked(self, key):
        return self.attempts.get(key, 0) >= 5

    def record_failed_login(self, key):
        self.attempts[key] = self.attempts.get(key, 0) + 1

    def reset_login_attempts(self, key):
        self.attempts[key] = 0


@pytest.fixture
def setup_auth():
    repository = FakeAuthRepository()
    service = AuthService(repository)
    return service, repository


def test_register_creates_user_without_exposing_password_hash(setup_auth):
    service, repository = setup_auth

    user = service.register(
        username="yahya_01",
        display_name="Yahya",
        preferred_lang="English",
        password="StrongPassword123!",
    )

    assert user.user_id == "NOWV-TEST1234"
    assert user.profile["username"] == "yahya_01"
    assert "nowv_id" not in user.profile
    assert "password_hash" not in user.profile
    assert repository.users["NOWV-TEST1234"]["password_hash"]


def test_duplicate_username_is_rejected(setup_auth):
    service, _ = setup_auth

    service.register(
        username="yahya_01",
        display_name="Yahya",
        preferred_lang="English",
        password="StrongPassword123!",
    )

    with pytest.raises(UsernameUnavailableError):
        service.register(
            username="yahya_01",
            display_name="Another User",
            preferred_lang="English",
            password="AnotherPassword123!",
        )


def test_invalid_username_is_rejected(setup_auth):
    service, _ = setup_auth

    with pytest.raises(InvalidRegistrationError):
        service.register(
            username="01invalid",
            display_name="Yahya",
            preferred_lang="English",
            password="StrongPassword123!",
        )


def test_login_by_username(setup_auth):
    service, _ = setup_auth

    service.register(
        username="yahya_01",
        display_name="Yahya",
        preferred_lang="English",
        password="StrongPassword123!",
    )

    user = service.login(
        identifier="YAHYA_01",
        password="StrongPassword123!",
    )

    assert user.profile["username"] == "yahya_01"


def test_login_by_existing_nowv_id(setup_auth):
    service, repository = setup_auth

    repository.users["NOWV-ABCD1234"] = {
        "nowv_id": "NOWV-ABCD1234",
        "username": None,
        "display_name": "Existing User",
        "preferred_lang": "English",
        "password_hash": hash_password("LegacyPassword123!"),
    }

    user = service.login(
        identifier="nowv-abcd1234",
        password="LegacyPassword123!",
    )

    assert user.user_id == "NOWV-ABCD1234"
    assert user.profile["username"] is None


def test_wrong_password_is_rejected_and_recorded(setup_auth):
    service, repository = setup_auth

    service.register(
        username="yahya_01",
        display_name="Yahya",
        preferred_lang="English",
        password="StrongPassword123!",
    )

    with pytest.raises(InvalidCredentialsError):
        service.login(
            identifier="yahya_01",
            password="WrongPassword123!",
        )

    assert sum(repository.attempts.values()) == 1



def test_unknown_account_dummy_hash_match_is_still_recorded_as_failure(
    setup_auth, monkeypatch
):
    service, repository = setup_auth
    password = "Dummy-Hash-Match-Test-2026!"

    monkeypatch.setattr(
        auth_module,
        "DUMMY_PASSWORD_HASH",
        hash_password(password),
    )

    with pytest.raises(InvalidCredentialsError):
        service.login(
            identifier="unknown_user",
            password=password,
        )

    assert sum(repository.attempts.values()) == 1


def test_unknown_account_is_rejected(setup_auth):
    service, repository = setup_auth

    with pytest.raises(InvalidCredentialsError):
        service.login(
            identifier="unknown_user",
            password="SomePassword123!",
        )

    assert sum(repository.attempts.values()) == 1


def test_locked_account_is_rejected(setup_auth):
    service, repository = setup_auth

    service.register(
        username="yahya_01",
        display_name="Yahya",
        preferred_lang="English",
        password="StrongPassword123!",
    )

    for _ in range(5):
        with pytest.raises(InvalidCredentialsError):
            service.login(
                identifier="yahya_01",
                password="WrongPassword123!",
            )

    with pytest.raises(LoginLockedError):
        service.login(
            identifier="yahya_01",
            password="StrongPassword123!",
        )



def test_login_rechecks_lockout_before_password_verification(
    setup_auth, monkeypatch
):
    service, repository = setup_auth

    service.register(
        username="yahya_01",
        display_name="Yahya",
        preferred_lang="English",
        password="StrongPassword123!",
    )

    original_check = repository.is_login_locked
    check_count = 0

    def lock_on_second_check(attempt_key):
        nonlocal check_count
        check_count += 1

        if check_count == 2:
            repository.attempts[attempt_key] = 5

        return original_check(attempt_key)

    monkeypatch.setattr(
        repository,
        "is_login_locked",
        lock_on_second_check,
    )

    with pytest.raises(LoginLockedError):
        service.login(
            identifier="yahya_01",
            password="StrongPassword123!",
        )

    assert check_count == 2


def test_successful_login_resets_failed_attempts(setup_auth):
    service, repository = setup_auth

    service.register(
        username="yahya_01",
        display_name="Yahya",
        preferred_lang="English",
        password="StrongPassword123!",
    )

    with pytest.raises(InvalidCredentialsError):
        service.login(
            identifier="yahya_01",
            password="WrongPassword123!",
        )

    service.login(
        identifier="yahya_01",
        password="StrongPassword123!",
    )

    assert all(value == 0 for value in repository.attempts.values())


def test_existing_user_can_claim_username(setup_auth):
    service, repository = setup_auth

    repository.users["NOWV-OLD12345"] = {
        "nowv_id": "NOWV-OLD12345",
        "username": None,
        "display_name": "Existing User",
        "preferred_lang": "English",
        "password_hash": hash_password("LegacyPassword123!"),
    }

    user = service.claim_username(
        user_id="NOWV-OLD12345",
        username="existing_user",
    )

    assert user["username"] == "existing_user"


def test_existing_username_cannot_be_changed(setup_auth):
    service, repository = setup_auth

    repository.users["NOWV-OLD12345"] = {
        "nowv_id": "NOWV-OLD12345",
        "username": "old_username",
        "display_name": "Existing User",
        "preferred_lang": "English",
        "password_hash": hash_password("LegacyPassword123!"),
    }

    with pytest.raises(InvalidRegistrationError):
        service.claim_username(
            user_id="NOWV-OLD12345",
            username="new_username",
        )


def test_password_hash_is_never_returned(setup_auth):
    service, _ = setup_auth

    user = service.register(
        username="yahya_01",
        display_name="Yahya",
        preferred_lang="English",
        password="StrongPassword123!",
    )

    assert user.user_id == "NOWV-TEST1234"
    assert set(user.profile) == {
        "username",
        "display_name",
        "preferred_lang",
    }
