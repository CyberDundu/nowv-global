from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator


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





class SellerApplicationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    seller_type: Literal["individual", "company"]
    shop_name: str = Field(min_length=1, max_length=120)
    shop_description: str | None = Field(default=None, max_length=2000)
    legal_name: str = Field(min_length=1, max_length=200)
    company_registration_number: str | None = Field(
        default=None, max_length=120
    )
    country: str = Field(min_length=1, max_length=100)
    city: str | None = Field(default=None, max_length=120)
    business_address: str | None = Field(default=None, max_length=500)
    contact_email: EmailStr | None = None
    contact_phone: str | None = Field(default=None, max_length=40)
    website_url: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def require_company_registration(self):
        if (
            self.seller_type == "company"
            and not (
                self.company_registration_number
                and self.company_registration_number.strip()
            )
        ):
            raise ValueError(
                "Company registration number is required for companies."
            )
        return self


class ApproveSellerApplicationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    reviewer_notes: str | None = Field(default=None, max_length=4000)


class RejectSellerApplicationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    rejection_reason: str = Field(min_length=1, max_length=2000)
    reviewer_notes: str | None = Field(default=None, max_length=4000)
