import pytest
from pydantic import ValidationError

from app.api.schemas import LoginRequest, RegisterRequest


def registration_data(password):
    return {
        "username": "yahya_01",
        "email": "yahya_01@example.com",
        "display_name": "Yahya",
        "preferred_lang": "English",
        "password": password,
    }


@pytest.mark.parametrize("length", [8, 128])
def test_registration_accepts_password_length_boundaries(length):
    RegisterRequest(**registration_data("x" * length))


@pytest.mark.parametrize("length", [7, 129])
def test_registration_rejects_password_outside_boundaries(length):
    with pytest.raises(ValidationError):
        RegisterRequest(**registration_data("x" * length))


@pytest.mark.parametrize("length", [1, 128])
def test_login_accepts_password_length_boundaries(length):
    LoginRequest(identifier="yahya_01", password="x" * length)


@pytest.mark.parametrize("length", [0, 129])
def test_login_rejects_password_outside_boundaries(length):
    with pytest.raises(ValidationError):
        LoginRequest(identifier="yahya_01", password="x" * length)
