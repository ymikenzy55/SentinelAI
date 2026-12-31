from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from sentinelai.api.dependencies import get_session, require_administrator
from sentinelai.api.rate_limiting import enforce_payment_rate_limit
from sentinelai.api.schemas import (
    AgentRunResponse,
    AuditLogResponse,
    RefundRegistrationRequest,
    RefundRegistrationResponse,
    RefundRejectionRequest,
    RefundResponse,
)
from sentinelai.models import AgentRun, AuditLog, Refund, Transaction, User
from sentinelai.repositories.refunds import (
    RefundRegistrationError,
    register_refund,
)
from sentinelai.repositories.support_records import record_audit_event

router = APIRouter()


@router.get("/admin/agent-runs", response_model=list[AgentRunResponse])
async def list_agent_runs(
    _: Annotated[User, Depends(require_administrator)],
    session: Annotated[AsyncSession, Depends(get_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[AgentRun]:
    result = await session.scalars(
        select(AgentRun).order_by(AgentRun.started_at.desc()).limit(limit)
    )
    return list(result)


@router.get("/admin/audit-logs", response_model=list[AuditLogResponse])
async def list_audit_logs(
    _: Annotated[User, Depends(require_administrator)],
    session: Annotated[AsyncSession, Depends(get_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[AuditLog]:
    result = await session.scalars(
        select(AuditLog).order_by(AuditLog.created_at.desc()).limit(limit)
    )
    return list(result)


@router.post(
    "/admin/refunds",
    response_model=RefundRegistrationResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_payment_rate_limit)],
)
async def register_external_refund(
    payload: RefundRegistrationRequest,
    administrator: Annotated[User, Depends(require_administrator)],
    session: Annotated[AsyncSession, Depends(get_session)],
    idempotency_key: Annotated[UUID, Header(alias="Idempotency-Key")],
) -> RefundRegistrationResponse:
    try:
        async with session.begin_nested():
            refund = await register_refund(
                session,
                transaction_id=payload.transaction_id,
                idempotency_key=idempotency_key,
                amount=Decimal(payload.amount),
            )
    except RefundRegistrationError as error:
        if error.reason == "transaction_not_found":
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Transaction not found.",
            ) from None
        if error.reason == "transaction_not_completed":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Only completed transactions can be tracked for refund.",
            ) from None
        if error.reason == "refund_exceeds_remaining_amount":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Refund amount exceeds the remaining refundable amount.",
            ) from None
        if error.reason == "refund_in_progress":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Another refund for this transaction is unresolved.",
            ) from None
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Idempotency key was already used for another refund.",
        ) from None
    except IntegrityError:
        existing = await session.scalar(
            select(Refund).where(Refund.idempotency_key == idempotency_key)
        )
        if (
            existing is not None
            and existing.transaction_id == payload.transaction_id
            and existing.amount == Decimal(payload.amount)
        ):
            refund = existing
        else:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Idempotency key was already used for another refund.",
            ) from None

    transaction = await session.get(Transaction, refund.transaction_id)
    if transaction is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transaction not found.",
        )
    return RefundRegistrationResponse(
        **RefundResponse.model_validate(refund).model_dump(),
        provider_deposit_id=transaction.provider_deposit_id,
    )


@router.post(
    "/admin/refunds/{provider_refund_id}/rejections",
    response_model=RefundResponse,
    dependencies=[Depends(enforce_payment_rate_limit)],
)
async def record_external_refund_rejection(
    provider_refund_id: UUID,
    payload: RefundRejectionRequest,
    administrator: Annotated[User, Depends(require_administrator)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Refund:
    refund = await session.scalar(
        select(Refund)
        .where(Refund.provider_refund_id == provider_refund_id)
        .with_for_update()
    )
    if refund is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Refund not found.",
        )
    if refund.status == "FAILED":
        return refund
    if refund.status != "REGISTERED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only a registered refund can be marked provider-rejected.",
        )
    refund.status = "FAILED"
    await record_audit_event(
        session,
        agent_run_id=None,
        actor_type="administrator",
        actor_id=administrator.id,
        action="refund.provider_rejection",
        resource_type="refund",
        resource_id=refund.id,
        outcome="recorded",
        details={"reason": payload.reason},
    )
    await session.flush()
    await session.refresh(refund)
    return refund
