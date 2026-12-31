from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from sentinelai.domain.transaction_rules import validate_amount


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: str = Field(min_length=12, max_length=128)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: EmailStr
    role: Literal["customer", "administrator"]
    active: bool
    created_at: datetime


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int


class PaymentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: str = Field(min_length=1, max_length=24)
    currency: Literal["GHS"] = "GHS"
    provider: str = Field(pattern=r"^[A-Z][A-Z0-9_]{0,63}$")
    phone_number: str = Field(pattern=r"^[0-9]{8,15}$")

    @field_validator("amount")
    @classmethod
    def validate_amount_string(cls, value: str) -> str:
        try:
            amount = Decimal(value)
            validate_amount(amount, "GHS")
        except (InvalidOperation, TypeError, ValueError):
            raise ValueError("Amount must be a positive GHS decimal string.") from None
        return value


class TransactionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    provider_deposit_id: UUID
    amount: Decimal
    currency: str
    state: str
    created_at: datetime
    updated_at: datetime


class RefundRegistrationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    transaction_id: UUID
    amount: str = Field(min_length=1, max_length=24)

    @field_validator("amount")
    @classmethod
    def validate_refund_amount(cls, value: str) -> str:
        try:
            validate_amount(Decimal(value), "GHS")
        except (InvalidOperation, TypeError, ValueError):
            raise ValueError("Amount must be a positive GHS decimal string.") from None
        return value


class RefundRejectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=256)


class RefundResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    customer_id: UUID
    transaction_id: UUID
    provider_refund_id: UUID
    amount: Decimal
    currency: str
    status: str
    created_at: datetime
    updated_at: datetime


class RefundRegistrationResponse(RefundResponse):
    provider_deposit_id: UUID


class PaymentInitiationResponse(BaseModel):
    transaction: TransactionResponse
    provider_status: str


class ConversationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    state: str
    created_at: datetime
    updated_at: datetime


class MessageCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=8000)


class MessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    sequence_number: int
    role: str
    content: str
    created_at: datetime


class ConversationDetailResponse(ConversationResponse):
    messages: list[MessageResponse]


class DisputeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    transaction_id: UUID
    category: str
    description: str
    state: str
    created_at: datetime
    updated_at: datetime


class AgentRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    conversation_id: UUID
    status: str
    model_name: str
    correction_count: int
    started_at: datetime
    completed_at: datetime | None
    error_code: str | None


class AuditLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    actor_type: str
    actor_id: UUID | None
    action: str
    resource_type: str
    resource_id: UUID | None
    outcome: str
    details: dict[str, str]
    created_at: datetime
