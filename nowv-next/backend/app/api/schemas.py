from pydantic import BaseModel, ConfigDict, Field


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    username: str = Field(min_length=3, max_length=24)
    display_name: str = Field(min_length=2, max_length=40)
    preferred_lang: str = Field(min_length=2, max_length=30)
    password: str = Field(min_length=8, max_length=128)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    identifier: str = Field(min_length=1, max_length=40)
    password: str = Field(min_length=1, max_length=128)


class ClaimUsernameRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    username: str = Field(min_length=3, max_length=24)
