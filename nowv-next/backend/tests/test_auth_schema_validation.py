import pytest
from pydantic import ValidationError

from app.api.schemas import (
    ClaimUsernameRequest,
    LoginRequest,
    RegisterRequest,
)


@pytest.mark.parametrize(
    "model,payload",
    [
        (RegisterRequest, {
            "username": "yahya_01",
            "display_name": "Yahya",
            "preferred_lang": "English",
            "password": "StrongPassword123!",
            "admin": True,
        }),
        (LoginRequest, {
            "identifier": "yahya_01",
            "password": "StrongPassword123!",
            "admin": True,
        }),
        (ClaimUsernameRequest, {
            "username": "yahya_01",
            "admin": True,
        }),
    ],
)
def test_request_models_reject_extra_fields(model, payload):
    with pytest.raises(ValidationError):
        model.model_validate(payload)


@pytest.mark.parametrize(
    "model,payload",
    [
        (RegisterRequest, {
            "username": 123,
            "display_name": "Yahya",
            "preferred_lang": "English",
            "password": "StrongPassword123!",
        }),
        (LoginRequest, {
            "identifier": 123,
            "password": "StrongPassword123!",
        }),
        (ClaimUsernameRequest, {
            "username": 123,
        }),
    ],
)
def test_request_models_reject_wrong_types(model, payload):
    with pytest.raises(ValidationError):
        model.model_validate(payload)
