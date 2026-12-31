import asyncio
import json
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError

from sentinelai.agents.groq import (
    GroqAuthenticationError,
    GroqResponseError,
    GroqUnavailableError,
)
from sentinelai.agents.policy import enforce_agent_policy
from sentinelai.agents.schemas import (
    CustomerSupportEvidence,
    CustomerSupportRequest,
    CustomerSupportResult,
    ProposedAction,
    VerificationResult,
)
from sentinelai.agents.support import (
    CustomerSupportAgent,
)
from sentinelai.agents.tools import (
    PaymentInvestigationTools,
    PaymentStatusResult,
    TransactionListResult,
    TransactionSummary,
    TransactionToolInput,
    UnauthorizedTransactionAccess,
)
from sentinelai.agents.verification import SentinelAIVerifier
from sentinelai.core.config import GroqSettings, load_groq_settings
from sentinelai.integrations.pawapay.schemas import DepositFound
from sentinelai.models import Transaction


def settings(**overrides):
    return GroqSettings(groq_api_key="test-key", **overrides)


def run_agent(handler, request):
    async def run():
        async with CustomerSupportAgent(
            settings(), transport=httpx.MockTransport(handler)
        ) as agent:
            return await agent.respond(request)

    return asyncio.run(run())


def groq_envelope(result):
    return {
        "choices": [
            {
                "message": {
                    "content": json.dumps(result),
                }
            }
        ]
    }


def test_groq_settings_are_component_scoped(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "environment-key")
    result = load_groq_settings()
    assert result.groq_api_key.get_secret_value() == "environment-key"
    assert "environment-key" not in repr(result)


@pytest.mark.parametrize("key", ["", " ", "bad\nkey", "not-ascii-\u00e9"])
def test_invalid_groq_keys_are_rejected(key):
    with pytest.raises(ValidationError):
        GroqSettings(groq_api_key=key)


def test_support_response_contract_preserves_evidence_only():
    transaction_id = uuid4()
    result = CustomerSupportResult(
        intent="transaction_status",
        transaction_ids=[transaction_id],
        missing_information=[],
        findings=["The internal record is PENDING."],
        proposed_resolution="Continue polling before any final determination.",
        draft_customer_response=(
            "Your payment is still pending. We are continuing to verify it."
        ),
        proposed_action=ProposedAction(action="respond", transaction_id=None),
    )
    assert result.transaction_ids == [transaction_id]
    assert "customer" not in result.model_dump()


def test_support_request_rejects_extra_fields():
    with pytest.raises(ValidationError):
        CustomerSupportRequest(
            customer_message="Investigate payment",
            evidence=[],
            authorization_bypass=True,
        )


def test_agent_requests_structured_output_and_redacts_key():
    transaction_id = uuid4()
    request = CustomerSupportRequest(
        customer_message="Can you investigate my payment?",
        evidence=[
            CustomerSupportEvidence(
                source="internal",
                transaction_id=transaction_id,
                summary="The internal transaction is PENDING.",
            )
        ],
    )

    def handler(request_payload):
        assert request_payload.method == "POST"
        assert (
            str(request_payload.url)
            == "https://api.groq.com/openai/v1/chat/completions"
        )
        assert request_payload.headers["Authorization"] == "Bearer test-key"
        body = json.loads(request_payload.content)
        assert body["model"] == "openai/gpt-oss-20b"
        assert body["response_format"]["type"] == "json_schema"
        assert body["response_format"]["json_schema"]["strict"] is True
        assert "invent" in body["messages"][0]["content"]
        return httpx.Response(
            200,
            json=groq_envelope(
                {
                    "intent": "transaction_status",
                    "transaction_ids": [str(transaction_id)],
                    "missing_information": [],
                    "findings": ["The internal transaction is PENDING."],
                    "proposed_resolution": "Continue verification.",
                    "draft_customer_response": (
                        "We are continuing to verify the payment."
                    ),
                    "proposed_action": {
                        "action": "respond",
                        "transaction_id": None,
                    },
                }
            ),
        )

    result = run_agent(handler, request)
    assert isinstance(result, CustomerSupportResult)
    assert result.intent == "transaction_status"
    assert result.transaction_ids == [transaction_id]


@pytest.mark.parametrize("status_code", [401, 403])
def test_authentication_errors_are_redacted(status_code):
    def handler(request):
        return httpx.Response(status_code, text="sensitive-provider-content")

    request = CustomerSupportRequest(customer_message="Check a payment")
    with pytest.raises(GroqAuthenticationError) as error:
        run_agent(handler, request)
    assert "sensitive-provider-content" not in str(error.value)


@pytest.mark.parametrize("status_code", [429, 500, 502, 503])
def test_temporary_errors_are_explicit(status_code):
    request = CustomerSupportRequest(customer_message="Check a payment")
    with pytest.raises(GroqUnavailableError):
        run_agent(
            lambda _: httpx.Response(status_code),
            request,
        )


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"choices": []},
        {"choices": [{"message": {"content": "not json"}}]},
        {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "intent": "unknown",
                                "draft_customer_response": "Unsupported",
                            }
                        )
                    }
                }
            ]
        },
    ],
)
def test_invalid_responses_fail_closed(payload):
    request = CustomerSupportRequest(customer_message="Check a payment")
    with pytest.raises(GroqResponseError):
        run_agent(lambda _: httpx.Response(200, json=payload), request)


def test_investigation_tool_rejects_another_customer_transaction():
    session = MagicMock()
    session.scalar = AsyncMock(return_value=None)
    pawapay = MagicMock()
    tools = PaymentInvestigationTools(
        session,
        customer_id=uuid4(),
        pawapay=pawapay,
    )

    async def run():
        await tools.get_transaction_details(
            TransactionToolInput(transaction_id=uuid4())
        )

    with pytest.raises(UnauthorizedTransactionAccess):
        asyncio.run(run())
    pawapay.get_deposit.assert_not_called()


def test_verify_payment_status_matches_internal_and_provider_records():
    customer_id = uuid4()
    transaction = Transaction(
        id=uuid4(),
        customer_id=customer_id,
        provider_deposit_id=uuid4(),
        idempotency_key=uuid4(),
        amount=Decimal("250.50"),
        currency="GHS",
        state="PENDING",
    )
    session = MagicMock()
    session.scalar = AsyncMock(side_effect=[transaction, None])
    session.flush = AsyncMock()
    pawapay = MagicMock()
    pawapay.get_deposit = AsyncMock(
        return_value=DepositFound(
            status="FOUND",
            data={
                "depositId": str(transaction.provider_deposit_id),
                "status": "COMPLETED",
                "amount": "250.50",
                "currency": "GHS",
            },
        )
    )
    tools = PaymentInvestigationTools(
        session,
        customer_id=customer_id,
        pawapay=pawapay,
    )

    result = asyncio.run(
        tools.verify_payment_status(TransactionToolInput(transaction_id=transaction.id))
    )
    assert result.lookup_status == "FOUND"
    assert result.provider_status == "COMPLETED"
    assert result.internal_state == "COMPLETED"
    assert result.amount_matches is True
    assert result.currency_matches is True


def test_customer_transaction_list_requires_typed_arguments():
    session = MagicMock()
    tools = PaymentInvestigationTools(
        session,
        customer_id=uuid4(),
        pawapay=MagicMock(),
    )
    with pytest.raises(TypeError, match="TransactionListInput"):
        asyncio.run(tools.get_customer_transactions({"limit": 20}))


def test_support_agent_dispatches_only_purpose_built_tools():
    transaction_id = uuid4()
    tools_result = TransactionListResult(
        transactions=[
            TransactionSummary(
                transaction_id=transaction_id,
                provider_deposit_id=uuid4(),
                amount=Decimal("250.50"),
                currency="GHS",
                state="PENDING",
            )
        ]
    )
    tools = PaymentInvestigationTools(
        MagicMock(),
        customer_id=uuid4(),
        pawapay=MagicMock(),
    )
    tools.get_customer_transactions = AsyncMock(return_value=tools_result)
    request = CustomerSupportRequest(
        customer_message="List my pending payments",
        evidence=[],
    )
    calls = 0

    def handler(request_payload):
        nonlocal calls
        calls += 1
        if calls == 1:
            assert "tools" in json.loads(request_payload.content)
            assert "response_format" not in json.loads(request_payload.content)
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "call-1",
                                        "type": "function",
                                        "function": {
                                            "name": "get_customer_transactions",
                                            "arguments": '{"limit":20}',
                                        },
                                    }
                                ],
                            }
                        }
                    ]
                },
            )
        body = json.loads(request_payload.content)
        if calls == 2:
            assert body["messages"][2]["role"] == "assistant"
            assert body["messages"][3]["role"] == "tool"
            return httpx.Response(
                200,
                json={"choices": [{"message": {"role": "assistant", "content": None}}]},
            )
        assert body["response_format"]["json_schema"]["strict"] is True
        return httpx.Response(
            200,
            json=groq_envelope(
                {
                    "intent": "transaction_status",
                    "transaction_ids": [str(transaction_id)],
                    "missing_information": [],
                    "findings": ["The customer has a PENDING transaction."],
                    "proposed_resolution": "Continue verification.",
                    "draft_customer_response": (
                        "We are continuing to verify your payment."
                    ),
                    "proposed_action": {
                        "action": "respond",
                        "transaction_id": None,
                    },
                }
            ),
        )

    async def run():
        async with CustomerSupportAgent(
            settings(), transport=httpx.MockTransport(handler)
        ) as agent:
            return await agent.respond_with_tools(request, tools)

    result = asyncio.run(run())
    assert result.intent == "transaction_status"
    assert calls == 3


def verification_result(decision="approved"):
    return VerificationResult(
        decision=decision,
        reason="The draft is supported by the evidence.",
        feedback=[],
        unsupported_claims=[],
        risk_indicators=[],
    )


@pytest.mark.parametrize("action", ["refund", "payout", "create_dispute_case"])
def test_policy_denies_unimplemented_or_financial_actions(action):
    proposed_action = ProposedAction(action=action, transaction_id=None)
    decision = enforce_agent_policy(
        authenticated_customer_id=uuid4(),
        transaction_owners={},
        proposed_action=proposed_action,
        verification=verification_result(),
    )
    assert decision.permitted is False


def test_policy_requires_verification_approval():
    decision = enforce_agent_policy(
        authenticated_customer_id=uuid4(),
        transaction_owners={},
        proposed_action=ProposedAction(action="respond", transaction_id=None),
        verification=verification_result("needs_correction"),
    )
    assert decision.permitted is False


def test_policy_blocks_reported_unsupported_claims_even_if_model_approves():
    verification = VerificationResult(
        decision="approved",
        reason="The model approved the draft.",
        feedback=[],
        unsupported_claims=["The agent claimed the refund was completed."],
        risk_indicators=[],
    )
    decision = enforce_agent_policy(
        authenticated_customer_id=uuid4(),
        transaction_owners={},
        proposed_action=ProposedAction(action="respond", transaction_id=None),
        verification=verification,
    )
    assert decision.permitted is False


def test_policy_checks_resource_owner_for_status_verification():
    customer_id = uuid4()
    transaction_id = uuid4()
    action = ProposedAction(
        action="verify_payment_status",
        transaction_id=transaction_id,
    )
    authorized = enforce_agent_policy(
        authenticated_customer_id=customer_id,
        transaction_owners={transaction_id: customer_id},
        proposed_action=action,
        verification=verification_result(),
    )
    unauthorized = enforce_agent_policy(
        authenticated_customer_id=customer_id,
        transaction_owners={transaction_id: uuid4()},
        proposed_action=action,
        verification=verification_result(),
    )
    assert authorized.permitted is True
    assert unauthorized.permitted is False


def test_verifier_uses_fresh_authorized_evidence_and_reviews_response():
    customer_id = uuid4()
    transaction_id = uuid4()
    transaction = TransactionSummary(
        transaction_id=transaction_id,
        provider_deposit_id=uuid4(),
        amount=Decimal("250.50"),
        currency="GHS",
        state="PENDING",
    )
    tools = PaymentInvestigationTools(
        MagicMock(),
        customer_id=customer_id,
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
        findings=["The transaction is still pending."],
        proposed_resolution="Continue status monitoring.",
        draft_customer_response="Your payment remains pending.",
        proposed_action=ProposedAction(
            action="verify_payment_status",
            transaction_id=transaction_id,
        ),
    )
    observed_prompt = {}

    def handler(request):
        body = json.loads(request.content)
        observed_prompt.update(json.loads(body["messages"][1]["content"]))
        return httpx.Response(
            200,
            json=groq_envelope(
                {
                    "decision": "approved",
                    "reason": "The response matches provider and internal records.",
                    "feedback": [],
                    "unsupported_claims": [],
                    "risk_indicators": [],
                }
            ),
        )

    async def run():
        async with SentinelAIVerifier(
            settings(),
            transport=httpx.MockTransport(handler),
        ) as verifier:
            return await verifier.verify(
                customer_message="What happened to my payment?",
                original_evidence=[
                    CustomerSupportEvidence(
                        source="internal",
                        transaction_id=transaction_id,
                        summary="Earlier internal state was SUBMITTED.",
                    )
                ],
                support_result=support_result,
                tools=tools,
            )

    result = asyncio.run(run())
    assert result.decision == "approved"
    assert len(observed_prompt["independently_retrieved_evidence"]) == 2
    assert observed_prompt["original_evidence"][0]["summary"].endswith("SUBMITTED.")
    tools.get_transaction_details.assert_awaited_once()
    tools.verify_payment_status.assert_awaited_once()


def test_verifier_forces_correction_for_unauthorized_transaction_reference():
    transaction_id = uuid4()
    tools = PaymentInvestigationTools(
        MagicMock(),
        customer_id=uuid4(),
        pawapay=MagicMock(),
    )
    tools.get_transaction_details = AsyncMock(
        side_effect=UnauthorizedTransactionAccess(
            "Transaction is unavailable for this customer."
        )
    )
    support_result = CustomerSupportResult(
        intent="transaction_status",
        transaction_ids=[transaction_id],
        missing_information=[],
        findings=["The payment completed."],
        proposed_resolution="Confirm success.",
        draft_customer_response="Your payment completed.",
        proposed_action=ProposedAction(
            action="verify_payment_status",
            transaction_id=transaction_id,
        ),
    )
    observed_prompt = {}

    def handler(request):
        observed_prompt.update(
            json.loads(json.loads(request.content)["messages"][1]["content"])
        )
        return httpx.Response(
            200,
            json=groq_envelope(
                {
                    "decision": "approved",
                    "reason": "Approved.",
                    "feedback": [],
                    "unsupported_claims": [],
                    "risk_indicators": [],
                }
            ),
        )

    async def run():
        async with SentinelAIVerifier(
            settings(),
            transport=httpx.MockTransport(handler),
        ) as verifier:
            return await verifier.verify(
                customer_message="Check my payment.",
                original_evidence=[],
                support_result=support_result,
                tools=tools,
            )

    result = asyncio.run(run())
    assert result.decision == "needs_correction"
    assert result.risk_indicators
    assert observed_prompt["independently_retrieved_evidence"] == []
