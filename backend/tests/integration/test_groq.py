"""Opt-in real Groq structured-output test."""

import asyncio
import os
from pathlib import Path

import pytest
from pydantic import ValidationError

from sentinelai.agents.schemas import CustomerSupportRequest, CustomerSupportResult
from sentinelai.agents.support import CustomerSupportAgent, GroqAgentError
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
