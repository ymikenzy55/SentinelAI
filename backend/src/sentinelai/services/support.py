from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from sentinelai.agents.schemas import CustomerSupportRequest
from sentinelai.agents.support import CustomerSupportAgent
from sentinelai.agents.tools import PaymentInvestigationTools
from sentinelai.agents.verification import SentinelAIVerifier
from sentinelai.agents.workflow import build_support_workflow
from sentinelai.core.config import load_groq_settings
from sentinelai.integrations.pawapay.client import PawaPayClient
from sentinelai.models import Conversation, Message
from sentinelai.repositories.support_records import (
    append_message,
    create_agent_run,
    finish_agent_run,
    record_audit_event,
    record_verification,
)


class SupportConversationNotFound(Exception):
    """The conversation is missing, inactive, or not owned by the customer."""


class SupportNotConfigured(Exception):
    """The support workflow credentials are not configured."""


async def process_support_message(
    session: AsyncSession,
    *,
    customer_id: UUID,
    conversation_id: UUID,
    content: str,
    pawapay: PawaPayClient,
) -> Message:
    conversation = await session.scalar(
        select(Conversation)
        .where(
            Conversation.id == conversation_id,
            Conversation.customer_id == customer_id,
            Conversation.state == "ACTIVE",
        )
        .with_for_update()
    )
    if conversation is None:
        raise SupportConversationNotFound
    try:
        settings = load_groq_settings()
    except ValidationError:
        raise SupportNotConfigured from None

    last_sequence = await session.scalar(
        select(func.max(Message.sequence_number)).where(
            Message.conversation_id == conversation.id
        )
    )
    sequence = (last_sequence or 0) + 1
    customer_message = await append_message(
        session,
        customer_id=customer_id,
        conversation_id=conversation.id,
        sequence_number=sequence,
        role="customer",
        content=content,
    )
    if customer_message is None:
        raise SupportConversationNotFound

    run = await create_agent_run(
        session,
        customer_id=customer_id,
        conversation_id=conversation.id,
        model_name=settings.groq_model,
    )
    if run is None:
        raise SupportConversationNotFound

    tools = PaymentInvestigationTools(session, customer_id=customer_id, pawapay=pawapay)
    async with (
        CustomerSupportAgent(settings) as support_agent,
        SentinelAIVerifier(settings) as verifier,
    ):
        workflow = build_support_workflow(
            customer_id=customer_id,
            support_agent=support_agent,
            verifier=verifier,
            tools=tools,
        )
        result = await workflow.ainvoke(
            {"request": CustomerSupportRequest(customer_message=content)}
        )

    if result.get("error_code"):
        await finish_agent_run(
            session,
            customer_id=customer_id,
            agent_run_id=run.id,
            status="FAILED",
            error_code=result["error_code"],
        )
        response_text = (
            "I'm unable to verify that information right now. Please try again later."
        )
        await record_audit_event(
            session,
            agent_run_id=run.id,
            actor_type="agent",
            actor_id=None,
            action="support.response",
            resource_type="conversation",
            resource_id=conversation.id,
            outcome="denied",
            details={"error_code": result["error_code"]},
        )
    else:
        decision = result["policy_decision"]
        verification = result["verification_result"]
        await record_verification(
            session,
            customer_id=customer_id,
            agent_run_id=run.id,
            result=verification,
        )
        permitted = decision.permitted and verification.decision == "approved"
        response_text = (
            result["support_result"].draft_customer_response
            if permitted
            else "I can't safely confirm that yet. Please try again later."
        )
        await finish_agent_run(
            session,
            customer_id=customer_id,
            agent_run_id=run.id,
            status="COMPLETED" if permitted else "NEEDS_CORRECTION",
        )
        await record_audit_event(
            session,
            agent_run_id=run.id,
            actor_type="agent",
            actor_id=None,
            action="support.response",
            resource_type="conversation",
            resource_id=conversation.id,
            outcome="allowed" if permitted else "denied",
            details={"policy_permitted": str(decision.permitted).lower()},
        )

    response_message = await append_message(
        session,
        customer_id=customer_id,
        conversation_id=conversation.id,
        sequence_number=sequence + 1,
        role="assistant",
        content=response_text,
    )
    if response_message is None:
        raise SupportConversationNotFound
    return response_message
