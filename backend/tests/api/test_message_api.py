import asyncio
from uuid import uuid4

import pytest
from sqlalchemy import select

import sentinelai.services.support as support_service
from sentinelai.agents.policy import PolicyDecision
from sentinelai.agents.schemas import (
    CustomerSupportResult,
    ProposedAction,
    VerificationResult,
)
from sentinelai.core.config import AuthSettings, GroqSettings
from sentinelai.core.security import create_access_token, hash_password
from sentinelai.models import AgentRun, AuditLog, Conversation, Message, User

AUTH_SETTINGS = AuthSettings(
    auth_secret_key="test-only-secret-key-with-at-least-32-bytes",
)


@pytest.mark.parametrize(
    ("approved", "expected_response"),
    [
        (True, "Your payment is still processing."),
        (False, "I can't safely confirm that yet. Please try again later."),
    ],
)
def test_message_endpoint_persists_workflow_and_only_returns_approved_draft(
    api, monkeypatch, approved, expected_response
):
    async def seed():
        async with api.sessions() as session:
            user = User(
                id=uuid4(),
                email="message@example.com",
                password_hash=hash_password("correct horse battery"),
            )
            conversation = Conversation(
                id=uuid4(),
                customer_id=user.id,
                state="ACTIVE",
            )
            session.add_all([user, conversation])
            await session.commit()
            return user.id, conversation.id

    customer_id, conversation_id = asyncio.run(seed())
    api.client.app.state.pawapay_client = object()
    monkeypatch.setattr(
        support_service,
        "load_groq_settings",
        lambda: GroqSettings(groq_api_key="synthetic-test-api-key"),
    )

    verification = VerificationResult(
        decision="approved" if approved else "rejected",
        reason="Synthetic verifier result.",
        feedback=[],
        unsupported_claims=[],
        risk_indicators=[],
    )
    support_result = CustomerSupportResult(
        intent="transaction_status",
        transaction_ids=[],
        missing_information=[],
        findings=[],
        proposed_resolution="Wait for the provider's final status.",
        draft_customer_response="Your payment is still processing.",
        proposed_action=ProposedAction(action="respond", transaction_id=None),
    )
    policy = PolicyDecision(
        permitted=approved,
        action="respond",
        reason="Synthetic policy result.",
    )

    class FakeWorkflow:
        async def ainvoke(self, state):
            assert state["request"].customer_message == "What is my payment status?"
            return {
                "support_result": support_result,
                "verification_result": verification,
                "policy_decision": policy,
                "correction_count": 0,
            }

    monkeypatch.setattr(
        support_service,
        "build_support_workflow",
        lambda **_: FakeWorkflow(),
    )
    token = create_access_token(customer_id, AUTH_SETTINGS)
    response = api.client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        json={"content": "What is my payment status?"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    assert response.json()["role"] == "assistant"
    assert response.json()["content"] == expected_response

    async def verify_persistence():
        async with api.sessions() as session:
            messages = list(
                await session.scalars(
                    select(Message)
                    .where(Message.conversation_id == conversation_id)
                    .order_by(Message.sequence_number)
                )
            )
            runs = list(await session.scalars(select(AgentRun)))
            audits = list(await session.scalars(select(AuditLog)))
            return messages, runs, audits

    messages, runs, audits = asyncio.run(verify_persistence())
    assert [message.role for message in messages] == ["customer", "assistant"]
    assert [message.sequence_number for message in messages] == [1, 2]
    assert len(runs) == 1
    assert runs[0].status == ("COMPLETED" if approved else "NEEDS_CORRECTION")
    assert len(audits) == 1
