from uuid import UUID
from decimal import Decimal, InvalidOperation
from typing import Literal

from pydantic import (
    BaseModel,
    field_validator,
    ConfigDict,
    EmailStr,
    Field,
    model_validator,
)


def _parse_decimal_input(value):
    if isinstance(value, bool):
        raise ValueError("Price must be a decimal number.")
    if isinstance(value, (str, int, float)):
        try:
            return Decimal(str(value))
        except InvalidOperation as exc:
            raise ValueError("Price must be a valid decimal number.") from exc
    return value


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


class TypingStatusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    is_typing: bool


class ShareProductMessageRequest(BaseModel):

    model_config = ConfigDict(extra="forbid", strict=True)

    product_id: str = Field(min_length=36, max_length=36)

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


class ProductCreateRequest(BaseModel):
    @field_validator("price", mode="before")
    @classmethod
    def parse_price(cls, value):
        return _parse_decimal_input(value)

    model_config = ConfigDict(extra="forbid", strict=True)

    name: str = Field(min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=4000)
    price: Decimal = Field(
        gt=0, max_digits=20, decimal_places=6
    )
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    available_quantity: int = Field(ge=0)
    availability_status: Literal[
        "in_stock", "made_to_order", "out_of_stock"
    ]

    @model_validator(mode="after")
    def validate_availability(self):
        if self.availability_status == "in_stock" and self.available_quantity < 1:
            raise ValueError("In-stock products must have available quantity.")
        if self.availability_status == "out_of_stock" and self.available_quantity != 0:
            raise ValueError("Out-of-stock products must have zero available quantity.")
        return self


class ProductUpdateRequest(BaseModel):
    @field_validator("price", mode="before")
    @classmethod
    def parse_price(cls, value):
        return _parse_decimal_input(value)

    model_config = ConfigDict(extra="forbid", strict=True)

    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=4000)
    price: Decimal | None = Field(
        default=None, gt=0, max_digits=20, decimal_places=6
    )
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    available_quantity: int | None = Field(default=None, ge=0)
    availability_status: Literal[
        "in_stock", "made_to_order", "out_of_stock"
    ] | None = None

    @model_validator(mode="after")
    def validate_update(self):
        if not self.model_fields_set:
            raise ValueError("At least one product field must be provided.")
        if "name" in self.model_fields_set and self.name is None:
            raise ValueError("Product name cannot be null.")
        if "price" in self.model_fields_set and self.price is None:
            raise ValueError("Product price cannot be null.")
        if "currency" in self.model_fields_set and self.currency is None:
            raise ValueError("Currency cannot be null.")
        if "available_quantity" in self.model_fields_set and self.available_quantity is None:
            raise ValueError("Available quantity cannot be null.")
        if "availability_status" in self.model_fields_set and self.availability_status is None:
            raise ValueError("Availability status cannot be null.")
        return self


class CartItemQuantityRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    quantity: int = Field(ge=1, le=10000)



class MarketplaceCartConfirmationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    idempotency_key: str = Field(min_length=36, max_length=36)

    @field_validator("idempotency_key")
    @classmethod
    def validate_idempotency_key(cls, value):
        try:
            return str(UUID(value))
        except (TypeError, ValueError, AttributeError):
            raise ValueError(
                "A valid order confirmation UUID is required."
            ) from None


class MarketplaceOfferCreateRequest(BaseModel):
    @field_validator("unit_price", mode="before")
    @classmethod
    def parse_unit_price(cls, value):
        return _parse_decimal_input(value)

    model_config = ConfigDict(extra="forbid", strict=True)

    conversation_id: str = Field(min_length=36, max_length=36)
    product_id: str = Field(min_length=36, max_length=36)
    quantity: int = Field(ge=1, le=10000)
    unit_price: Decimal = Field(
        gt=0, max_digits=20, decimal_places=6
    )
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    note: str | None = Field(default=None, max_length=500)


class MarketplaceOfferRespondRequest(BaseModel):
    @field_validator("unit_price", mode="before")
    @classmethod
    def parse_unit_price(cls, value):
        if value is None:
            return None
        return _parse_decimal_input(value)

    model_config = ConfigDict(extra="forbid", strict=True)

    action: Literal["accept", "reject", "counter"]
    quantity: int | None = Field(default=None, ge=1, le=10000)
    unit_price: Decimal | None = Field(
        default=None, gt=0, max_digits=20, decimal_places=6
    )
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    note: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def validate_response_terms(self):
        terms = (self.quantity, self.unit_price, self.currency, self.note)
        if self.action == "counter":
            if (
                self.quantity is None
                or self.unit_price is None
                or self.currency is None
            ):
                raise ValueError(
                    "Counteroffers require quantity, unit price and currency."
                )
        elif any(value is not None for value in terms):
            raise ValueError(
                "Offer terms may only be supplied for a counteroffer."
            )
        return self


class CreateCallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    conversation_id: str = Field(min_length=36, max_length=36)
    call_type: Literal["voice", "video"]
