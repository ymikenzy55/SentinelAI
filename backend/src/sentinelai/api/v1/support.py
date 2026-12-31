from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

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
from sentinelai.integrations.pawapay.client import PawaPayClient
from sentinelai.models import Conversation, Dispute, Message, User
from sentinelai.repositories.support_records import create_conversation
from sentinelai.services.support import (
    SupportConversationNotFound,
    SupportNotConfigured,
    process_support_message,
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
    try:
        return await process_support_message(
            session,
            customer_id=customer.id,
            conversation_id=conversation_id,
            content=payload.content,
            pawapay=pawapay,
        )
    except SupportNotConfigured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Customer support is not configured.",
        ) from None
    except SupportConversationNotFound:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found.",
        ) from None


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
