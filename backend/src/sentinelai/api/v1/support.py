from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from sentinelai.agents.schemas import CustomerSupportRequest
from sentinelai.agents.support import CustomerSupportAgent
from sentinelai.agents.tools import PaymentInvestigationTools
from sentinelai.agents.verification import SentinelAIVerifier
from sentinelai.agents.workflow import build_support_workflow
from sentinelai.api.dependencies import (
    get_current_user,
    get_pawapay_client,
    get_session,
)
from sentinelai.api.rate_limiting import enforce_support_rate_limit
from sentinelai.api.schemas import (
    ConversationDetailResponse,
    ConversationResponse,
    DisputeResponse,
    MessageCreateRequest,
    MessageResponse,
)
from sentinelai.core.config import load_groq_settings
from sentinelai.integrations.pawapay.client import PawaPayClient
from sentinelai.models import Conversation, Dispute, Message, User
from sentinelai.repositories.support_records import (
    append_message,
    create_agent_run,
    create_conversation,
    finish_agent_run,
    record_audit_event,
    record_verification,
)

router = APIRouter()


@router.post(
    "/conversations",
    response_model=ConversationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def start_conversation(
    customer: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Conversation:
    return await create_conversation(session, customer_id=customer.id)


@router.get("/conversations", response_model=list[ConversationResponse])
async def list_conversations(
    customer: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[Conversation]:
    result = await session.scalars(
        select(Conversation)
        .where(Conversation.customer_id == customer.id)
        .order_by(Conversation.updated_at.desc(), Conversation.id)
        .limit(limit)
    )
    return list(result)


@router.get(
    "/conversations/{conversation_id}", response_model=ConversationDetailResponse
)
async def get_conversation(
    conversation_id: UUID,
    customer: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict[str, object]:
    conversation = await session.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.customer_id == customer.id,
        )
    )
    if conversation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found.",
        )
    messages = await session.scalars(
        select(Message)
        .where(Message.conversation_id == conversation.id)
        .order_by(Message.sequence_number)
    )
    return {
        "id": conversation.id,
        "state": conversation.state,
        "created_at": conversation.created_at,
        "updated_at": conversation.updated_at,
        "messages": list(messages),
    }


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=MessageResponse,
    dependencies=[Depends(enforce_support_rate_limit)],
)
async def send_message(
    conversation_id: UUID,
    payload: MessageCreateRequest,
    customer: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    pawapay: Annotated[PawaPayClient, Depends(get_pawapay_client)],
) -> Message:
    conversation = await session.scalar(
        select(Conversation)
        .where(
            Conversation.id == conversation_id,
            Conversation.customer_id == customer.id,
            Conversation.state == "ACTIVE",
        )
        .with_for_update()
    )
    if conversation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found.",
        )
    try:
        settings = load_groq_settings()
    except ValidationError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Customer support is not configured.",
        ) from None

    last_sequence = await session.scalar(
        select(func.max(Message.sequence_number)).where(
            Message.conversation_id == conversation.id
        )
    )
    sequence = (last_sequence or 0) + 1
    customer_message = await append_message(
        session,
        customer_id=customer.id,
        conversation_id=conversation.id,
        sequence_number=sequence,
        role="customer",
        content=payload.content,
    )
    if customer_message is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found.",
        )

    run = await create_agent_run(
        session,
        customer_id=customer.id,
        conversation_id=conversation.id,
        model_name=settings.groq_model,
    )
    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found.",
        )

    tools = PaymentInvestigationTools(session, customer_id=customer.id, pawapay=pawapay)
    async with (
        CustomerSupportAgent(settings) as support_agent,
        SentinelAIVerifier(settings) as verifier,
    ):
        workflow = build_support_workflow(
            customer_id=customer.id,
            support_agent=support_agent,
            verifier=verifier,
            tools=tools,
        )
        result = await workflow.ainvoke(
            {"request": CustomerSupportRequest(customer_message=payload.content)}
        )

    if result.get("error_code"):
        await finish_agent_run(
            session,
            customer_id=customer.id,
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
            customer_id=customer.id,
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
            customer_id=customer.id,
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
        customer_id=customer.id,
        conversation_id=conversation.id,
        sequence_number=sequence + 1,
        role="assistant",
        content=response_text,
    )
    if response_message is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found.",
        )
    return response_message


@router.get("/disputes", response_model=list[DisputeResponse])
async def list_disputes(
    customer: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[Dispute]:
    result = await session.scalars(
        select(Dispute)
        .where(Dispute.customer_id == customer.id)
        .order_by(Dispute.created_at.desc(), Dispute.id)
        .limit(limit)
    )
    return list(result)


@router.get("/disputes/{dispute_id}", response_model=DisputeResponse)
async def get_dispute(
    dispute_id: UUID,
    customer: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Dispute:
    dispute = await session.scalar(
        select(Dispute).where(
            Dispute.id == dispute_id,
            Dispute.customer_id == customer.id,
        )
    )
    if dispute is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dispute not found.",
        )
    return dispute
