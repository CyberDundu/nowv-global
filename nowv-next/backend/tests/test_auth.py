import pytest

from app.core.security import hash_password
import app.services.auth as auth_module
from app.services.auth import (
    AuthService,
    InvalidCredentialsError,
    InvalidRegistrationError,
    LoginLockedError,
    LoginAdmissionUnavailableError,
    UsernameUnavailableError,
)


class FakeAuthRepository:
    def __init__(self):
        self.users = {}
        self.attempts = {}
        self.password_updates = []
        self.reservations = {}
        self.next_reservation_id = 1

    def get_user_by_identifier(self, identifier):
        for user in self.users.values():
            if user["nowv_id"] == identifier:
                return user
            if user.get("username") == identifier:
                return user
            if user.get("email") == identifier:
                return user
        return None

    def get_user_by_id(self, user_id):
        return self.users.get(user_id)

    def username_exists(self, username):
        return any(
            user.get("username") == username
            for user in self.users.values()
        )

    def email_exists(self, email):
        return any(
            user.get("email") == email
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

    def update_profile(self, *, user_id, display_name, preferred_lang):
        self.users[user_id]["display_name"] = display_name
        self.users[user_id]["preferred_lang"] = preferred_lang

    def is_login_locked(self, key):
        return self.attempts.get(key, 0) >= 5

    def record_failed_login(self, key):
        self.attempts[key] = self.attempts.get(key, 0) + 1

    def reset_login_attempts(self, key):
        self.attempts[key] = 0

    def reserve_login_attempt(self, key):
        active = sum(
            1 for attempt_key in self.reservations.values()
            if attempt_key == key
        )
        if self.attempts.get(key, 0) + active >= 5:
            return {
                "admitted": False,
                "is_locked": False,
                "reservation_id": None,
                "retry_after_seconds": 1,
            }

        reservation_id = f"reservation-{self.next_reservation_id}"
        self.next_reservation_id += 1
        self.reservations[reservation_id] = key
        return {
            "admitted": True,
            "is_locked": False,
            "reservation_id": reservation_id,
            "retry_after_seconds": 0,
        }

    def complete_login_attempt(self, reservation_id, *, succeeded):
        key = self.reservations.pop(reservation_id, None)
        if key is None:
            return {
                "completed": False,
                "is_locked": False,
                "failed_attempts": 0,
                "locked_until": None,
            }

        if succeeded:
            self.attempts[key] = 0
        else:
            self.attempts[key] = self.attempts.get(key, 0) + 1

        return {
            "completed": True,
            "is_locked": self.attempts[key] >= 5,
            "failed_attempts": self.attempts[key],
            "locked_until": None,
        }

    def release_login_attempt(self, reservation_id):
        return self.reservations.pop(reservation_id, None) is not None


@pytest.fixture
def setup_auth():
    repository = FakeAuthRepository()
    service = AuthService(repository)
    return service, repository


def test_update_profile_trims_and_returns_public_profile(setup_auth):
    service, repository = setup_auth
    repository.users["NOWV-TEST1234"] = {
        "nowv_id": "NOWV-TEST1234",
        "username": "yahya_01",
        "display_name": "Old Name",
        "preferred_lang": "English",
    }

    result = service.update_profile(
        user_id="NOWV-TEST1234",
        display_name="  New Name  ",
        preferred_lang="  French  ",
    )

    assert result == {
        "username": "yahya_01",
        "display_name": "New Name",
        "preferred_lang": "French",
    }


def test_update_profile_rejects_invalid_values_without_mutation(setup_auth):
    service, repository = setup_auth
    repository.users["NOWV-TEST1234"] = {
        "nowv_id": "NOWV-TEST1234",
        "username": "yahya_01",
        "display_name": "Original",
        "preferred_lang": "English",
    }

    with pytest.raises(InvalidRegistrationError):
        service.update_profile(
            user_id="NOWV-TEST1234",
            display_name="  ",
            preferred_lang="French",
        )

    with pytest.raises(InvalidRegistrationError):
        service.update_profile(
            user_id="NOWV-TEST1234",
            display_name="Updated",
            preferred_lang="  ",
        )

    assert repository.users["NOWV-TEST1234"]["display_name"] == "Original"
    assert repository.users["NOWV-TEST1234"]["preferred_lang"] == "English"


def test_update_profile_rejects_unknown_user(setup_auth):
    service, _ = setup_auth

    with pytest.raises(InvalidCredentialsError):
        service.update_profile(
            user_id="NOWV-MISSING",
            display_name="New Name",
            preferred_lang="French",
        )


def test_register_creates_user_without_exposing_password_hash(setup_auth):
    service, repository = setup_auth

    user = service.register(
        username="yahya_01",
        email="yahya@example.com",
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
        email="yahya@example.com",
        display_name="Yahya",
        preferred_lang="English",
        password="StrongPassword123!",
    )

    with pytest.raises(UsernameUnavailableError):
        service.register(
            username="yahya_01",
            email="yahya@example.com",
            display_name="Another User",
            preferred_lang="English",
            password="AnotherPassword123!",
        )


def test_invalid_username_is_rejected(setup_auth):
    service, _ = setup_auth

    with pytest.raises(InvalidRegistrationError):
        service.register(
            username="01invalid",
            email="yahya@example.com",
            display_name="Yahya",
            preferred_lang="English",
            password="StrongPassword123!",
        )


def test_login_by_username(setup_auth):
    service, repository = setup_auth

    service.register(
        username="yahya_01",
        email="yahya@example.com",
        display_name="Yahya",
        preferred_lang="English",
        password="StrongPassword123!",
    )

    repository.users["NOWV-TEST1234"]["email_verified_at"] = "2026-11-24T00:00:00+00:00"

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
        email="yahya@example.com",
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
        email="yahya@example.com",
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
        email="yahya@example.com",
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
        email="yahya@example.com",
        display_name="Yahya",
        preferred_lang="English",
        password="StrongPassword123!",
    )

    repository.users["NOWV-TEST1234"]["email_verified_at"] = "2026-11-24T00:00:00+00:00"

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
        email="yahya@example.com",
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


def test_reservation_release_failure_returns_admission_unavailable(
    setup_auth, monkeypatch
):
    service, repository = setup_auth

    def fail_verification(*args, **kwargs):
        raise RuntimeError("Simulated password verification failure.")

    def fail_release(reservation_id):
        raise RuntimeError("Simulated reservation release failure.")

    monkeypatch.setattr(auth_module, "verify_password", fail_verification)
    monkeypatch.setattr(repository, "release_login_attempt", fail_release)

    with pytest.raises(LoginAdmissionUnavailableError):
        service.login(
            identifier="unknown_user",
            password="SomePassword123!",
        )


def test_failed_completion_does_not_release_uncertain_reservation(
    setup_auth, monkeypatch
):
    service, repository = setup_auth

    def fail_completion(reservation_id, *, succeeded):
        raise RuntimeError("Simulated completion database failure.")

    def simulate_failed_password(*args, **kwargs):
        kwargs["before_verify"]()
        kwargs["on_failure"]()
        return False

    monkeypatch.setattr(
        repository, "complete_login_attempt", fail_completion
    )
    monkeypatch.setattr(
        auth_module, "verify_password", simulate_failed_password
    )

    with pytest.raises(
        RuntimeError, match="Simulated completion database failure."
    ):
        service.login(
            identifier="unknown_user",
            password="SomePassword123!",
        )

    assert len(repository.reservations) == 1
