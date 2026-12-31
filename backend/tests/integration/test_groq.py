"""Opt-in real Groq structured-output test."""

import asyncio
import os
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from pydantic import ValidationError

from sentinelai.agents.groq import GroqAgentError
from sentinelai.agents.schemas import (
    CustomerSupportEvidence,
    CustomerSupportRequest,
    CustomerSupportResult,
    ProposedAction,
)
from sentinelai.agents.support import CustomerSupportAgent
from sentinelai.agents.tools import (
    PaymentInvestigationTools,
    PaymentStatusResult,
    TransactionSummary,
)
from sentinelai.agents.verification import SentinelAIVerifier
from sentinelai.core.config import load_groq_settings


@pytest.mark.skipif(
    os.getenv("SENTINELAI_RUN_GROQ") != "1",
    reason="Real Groq test requires explicit opt-in and local credentials.",
)
def test_real_groq_structured_support_response():
    try:
        settings = load_groq_settings(Path(__file__).resolve().parents[3] / ".env")
    except ValidationError:
        pytest.fail("Groq configuration is missing or invalid.", pytrace=False)

    async def run():
        async with CustomerSupportAgent(settings) as agent:
            return await agent.respond(
                CustomerSupportRequest(
                    customer_message="Why is my payment investigation still pending?",
                    evidence=[
                        {
                            "source": "internal",
                            "summary": "The synthetic test transaction is PENDING.",
                        }
                    ],
                )
            )

    try:
        result = asyncio.run(run())
    except GroqAgentError as error:
        pytest.fail(str(error), pytrace=False)

    assert isinstance(result, CustomerSupportResult)


@pytest.mark.skipif(
    os.getenv("SENTINELAI_RUN_GROQ") != "1",
    reason="Real Groq test requires explicit opt-in and local credentials.",
)
def test_real_groq_sentinelai_verification_response():
    try:
        settings = load_groq_settings(Path(__file__).resolve().parents[3] / ".env")
    except ValidationError:
        pytest.fail("Groq configuration is missing or invalid.", pytrace=False)

    transaction_id = uuid4()
    transaction = TransactionSummary(
        transaction_id=transaction_id,
        provider_deposit_id=uuid4(),
        amount=Decimal("1.00"),
        currency="GHS",
        state="PENDING",
    )
    tools = PaymentInvestigationTools(
        MagicMock(),
        customer_id=uuid4(),
        pawapay=MagicMock(),
    )
    tools.get_transaction_details = AsyncMock(return_value=transaction)
    tools.verify_payment_status = AsyncMock(
        return_value=PaymentStatusResult(
            transaction_id=transaction_id,
            lookup_status="FOUND",
            provider_status="PROCESSING",
            internal_state="PENDING",
            amount_matches=True,
            currency_matches=True,
        )
    )
    support_result = CustomerSupportResult(
        intent="transaction_status",
        transaction_ids=[transaction_id],
        missing_information=[],
        findings=["Synthetic transaction is pending."],
        proposed_resolution="Continue verification.",
        draft_customer_response="The synthetic payment is still pending.",
        proposed_action=ProposedAction(
            action="verify_payment_status",
            transaction_id=transaction_id,
        ),
    )

    async def run():
        async with SentinelAIVerifier(settings) as verifier:
            return await verifier.verify(
                customer_message="Please check this synthetic payment.",
                original_evidence=[
                    CustomerSupportEvidence(
                        source="internal",
                        transaction_id=transaction_id,
                        summary="Synthetic record showed PENDING.",
                    )
                ],
                support_result=support_result,
                tools=tools,
            )

    try:
        result = asyncio.run(run())
    except GroqAgentError as error:
        pytest.fail(str(error), pytrace=False)

    assert result.decision in {"approved", "needs_correction", "rejected"}
