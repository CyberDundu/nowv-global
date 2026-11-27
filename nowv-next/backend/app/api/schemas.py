from pydantic import BaseModel, ConfigDict, EmailStr, Field


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    username: str = Field(min_length=3, max_length=24)
    email: EmailStr
    display_name: str = Field(min_length=2, max_length=40)
    preferred_lang: str = Field(min_length=2, max_length=30)
    password: str = Field(min_length=8, max_length=128)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    identifier: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=128)


class ResendVerificationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    email: EmailStr


class VerifyEmailRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    token: str = Field(min_length=32, max_length=128)


class ClaimUsernameRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    username: str = Field(min_length=3, max_length=24)


class UpdateProfileRequest(BaseModel):

    model_config = ConfigDict(extra="forbid", strict=True)

    display_name: str = Field(min_length=2, max_length=40)
    preferred_lang: str = Field(min_length=2, max_length=30)


class CreateDirectConversationRequest(BaseModel):

    model_config = ConfigDict(extra="forbid", strict=True)

    other_user_id: str = Field(min_length=6, max_length=40)


class SendMessageRequest(BaseModel):

    model_config = ConfigDict(extra="forbid", strict=True)

    body: str = Field(min_length=1, max_length=4000)
    source_language: str | None = Field(
        default=None, min_length=1, max_length=50
    )
    reply_to_message_id: str | None = Field(
        default=None, min_length=36, max_length=36
    )
    forwarded_from_message_id: str | None = Field(
        default=None, min_length=36, max_length=36
    )

class EditMessageRequest(BaseModel):

    model_config = ConfigDict(extra="forbid", strict=True)

    body: str = Field(min_length=1, max_length=4000)


class MessageReactionRequest(BaseModel):

    model_config = ConfigDict(extra="forbid", strict=True)

    emoji: str = Field(min_length=1, max_length=16)
