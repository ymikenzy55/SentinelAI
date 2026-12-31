import asyncio
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import httpx
import pytest

from sentinelai.agents.groq import GroqUnavailableError
from sentinelai.agents.schemas import (
    CustomerSupportRequest,
    CustomerSupportResult,
    ProposedAction,
    VerificationResult,
)
from sentinelai.agents.support import CustomerSupportAgent
from sentinelai.agents.tools import PaymentInvestigationTools
from sentinelai.agents.verification import SentinelAIVerifier
from sentinelai.agents.workflow import build_support_workflow
from sentinelai.core.config import GroqSettings


def settings():
    return GroqSettings(groq_api_key="test-key")


def support_result(action="respond"):
    return CustomerSupportResult(
        intent="transaction_status",
        transaction_ids=[],
        missing_information=[],
        findings=["No transaction was independently identified."],
        proposed_resolution="Ask for a transaction reference.",
        draft_customer_response="Please provide a transaction reference.",
        proposed_action=ProposedAction(action=action, transaction_id=None),
    )


def verification_result(decision):
    return VerificationResult(
        decision=decision,
        reason="Test decision.",
        feedback=["Revise the unsupported draft."] if decision != "approved" else [],
        unsupported_claims=[],
        risk_indicators=[],
    )


def build_test_components(support_handler, verifier_handler):
    tools = PaymentInvestigationTools(
        MagicMock(),
        customer_id=uuid4(),
        pawapay=MagicMock(),
    )
    tools.get_transaction_details = AsyncMock()
    support = CustomerSupportAgent(
        settings(),
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json={})),
    )
    support.respond_with_tools = AsyncMock(side_effect=support_handler)
    verifier = SentinelAIVerifier(
        settings(),
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json={})),
    )
    verifier.verify = AsyncMock(side_effect=verifier_handler)
    return tools, support, verifier


def test_workflow_runs_support_verification_and_policy():
    tools, support, verifier = build_test_components(
        lambda *_: support_result(),
        lambda **_: verification_result("approved"),
    )
    customer_id = uuid4()
    graph = build_support_workflow(
        customer_id=customer_id,
        support_agent=support,
        verifier=verifier,
        tools=tools,
    )

    async def run():
        return await graph.ainvoke(
            {
                "request": CustomerSupportRequest(
                    customer_message="Please investigate my payment."
                ),
                "correction_count": 0,
            }
        )

    result = asyncio.run(run())
    assert result["verification_result"].decision == "approved"
    assert result["policy_decision"].permitted is True
    support.respond_with_tools.assert_awaited_once()
    verifier.verify.assert_awaited_once()


def test_workflow_allows_only_one_correction():
    requests = []

    async def support_handler(request, _tools):
        requests.append(request)
        return support_result()

    decisions = iter(
        [verification_result("needs_correction"), verification_result("approved")]
    )
    tools, support, verifier = build_test_components(
        support_handler,
        lambda **_: next(decisions),
    )
    graph = build_support_workflow(
        customer_id=uuid4(),
        support_agent=support,
        verifier=verifier,
        tools=tools,
        max_corrections=1,
    )

    async def run():
        return await graph.ainvoke(
            {
                "request": CustomerSupportRequest(
                    customer_message="Please investigate my payment."
                ),
                "correction_count": 0,
            }
        )

    result = asyncio.run(run())
    assert len(requests) == 2
    assert requests[0].revision_feedback == []
    assert requests[1].revision_feedback
    assert result["correction_count"] == 1
    assert result["policy_decision"].permitted is True


def test_workflow_ends_denied_after_correction_limit():
    tools, support, verifier = build_test_components(
        lambda *_: support_result("refund"),
        lambda **_: verification_result("approved"),
    )
    graph = build_support_workflow(
        customer_id=uuid4(),
        support_agent=support,
        verifier=verifier,
        tools=tools,
        max_corrections=1,
    )

    async def run():
        return await graph.ainvoke(
            {
                "request": CustomerSupportRequest(
                    customer_message="Refund my payment."
                ),
                "correction_count": 0,
            }
        )

    result = asyncio.run(run())
    assert result["correction_count"] == 1
    assert result["policy_decision"].permitted is False
    assert result["policy_decision"].action == "refund"
    assert support.respond_with_tools.await_count == 2


def test_workflow_returns_safe_error_code_on_provider_failure():
    tools, support, verifier = build_test_components(
        AsyncMock(side_effect=GroqUnavailableError("safe public message")),
        AsyncMock(),
    )
    graph = build_support_workflow(
        customer_id=uuid4(),
        support_agent=support,
        verifier=verifier,
        tools=tools,
    )

    async def run():
        return await graph.ainvoke(
            {
                "request": CustomerSupportRequest(
                    customer_message="Please investigate my payment."
                ),
                "correction_count": 0,
            }
        )

    result = asyncio.run(run())
    assert result["error_code"] == "support_unavailable"
    verifier.verify.assert_not_awaited()


@pytest.mark.parametrize("max_corrections", [-1, 3, True, 1.5])
def test_workflow_rejects_unbounded_or_ambiguous_retry_limits(max_corrections):
    tools, support, verifier = build_test_components(AsyncMock(), AsyncMock())
    with pytest.raises((TypeError, ValueError)):
        build_support_workflow(
            customer_id=uuid4(),
            support_agent=support,
            verifier=verifier,
            tools=tools,
            max_corrections=max_corrections,
        )
