from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class CustomerSupportEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    source: Literal["internal", "provider"]
    transaction_id: UUID | None = None
    summary: str = Field(min_length=1, max_length=4000)


class CustomerSupportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    customer_message: str = Field(min_length=1, max_length=8000)
    evidence: list[CustomerSupportEvidence] = Field(default_factory=list, max_length=20)


class CustomerSupportResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    intent: Literal[
        "transaction_status",
        "missing_information",
        "dispute",
        "refund",
        "general_support",
    ]
    transaction_ids: list[UUID] = Field(max_length=20)
    missing_information: list[str] = Field(max_length=20)
    findings: list[str] = Field(max_length=20)
    proposed_resolution: str = Field(max_length=4000)
    draft_customer_response: str = Field(min_length=1, max_length=8000)
