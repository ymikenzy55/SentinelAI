"""Minimal read-only projection of the documented v2 deposit lookup response."""

from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator


class ProviderModel(BaseModel):
    # Ignore fields outside this projection, including payer phone and metadata.
    model_config = ConfigDict(extra="ignore", frozen=True, hide_input_in_errors=True)


class DepositRecord(ProviderModel):
    deposit_id: UUID = Field(alias="depositId", repr=False)
    # Preserve the provider's status without interpreting unknown values as success.
    status: str = Field(strict=True, pattern=r"^[A-Z][A-Z_]{0,63}$")
    amount: Decimal = Field(gt=0, allow_inf_nan=False, repr=False)
    currency: str = Field(strict=True, pattern=r"^[A-Z]{3}$")

    @field_validator("amount", mode="before")
    @classmethod
    def require_amount_string(cls, value: object) -> object:
        if not isinstance(value, str):
            raise ValueError("Provider amount must be a decimal string.")
        return value


class DepositFound(ProviderModel):
    status: Literal["FOUND"]
    data: DepositRecord = Field(repr=False)


class DepositNotFound(ProviderModel):
    status: Literal["NOT_FOUND"]
    data: None = None


class DepositInitiation(ProviderModel):
    deposit_id: UUID = Field(alias="depositId", repr=False)
    status: Literal["ACCEPTED", "REJECTED", "DUPLICATE_IGNORED"]
    created: str | None = None
    failure_reason: str | None = Field(default=None, alias="failureReason", repr=False)


class DepositCallback(ProviderModel):
    deposit_id: UUID = Field(alias="depositId", repr=False)
    status: str = Field(strict=True, pattern=r"^[A-Z][A-Z_]{0,63}$")
    amount: Decimal = Field(gt=0, allow_inf_nan=False, repr=False)
    currency: str = Field(strict=True, pattern=r"^[A-Z]{3}$")

    @field_validator("amount", mode="before")
    @classmethod
    def require_amount_string(cls, value: object) -> object:
        if not isinstance(value, str):
            raise ValueError("Provider amount must be a decimal string.")
        return value


class RefundCallback(ProviderModel):
    refund_id: UUID = Field(alias="refundId", repr=False)
    status: str = Field(strict=True, pattern=r"^[A-Z][A-Z_]{0,63}$")
    amount: Decimal = Field(gt=0, allow_inf_nan=False, repr=False)
    currency: str = Field(strict=True, pattern=r"^[A-Z]{3}$")

    @field_validator("amount", mode="before")
    @classmethod
    def require_amount_string(cls, value: object) -> object:
        if not isinstance(value, str):
            raise ValueError("Provider amount must be a decimal string.")
        return value


DepositLookup = Annotated[DepositFound | DepositNotFound, Field(discriminator="status")]
DEPOSIT_LOOKUP_ADAPTER = TypeAdapter(DepositLookup)
DEPOSIT_INITIATION_ADAPTER = TypeAdapter(DepositInitiation)
DEPOSIT_CALLBACK_ADAPTER = TypeAdapter(DepositCallback)
