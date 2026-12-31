from ipaddress import ip_address, ip_network
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from sentinelai.api.dependencies import get_session
from sentinelai.integrations.pawapay.schemas import DepositCallback
from sentinelai.models import Transaction
from sentinelai.repositories.support_records import record_audit_event
from sentinelai.repositories.transactions import record_provider_event

router = APIRouter()

_PAWAPAY_CALLBACK_NETWORKS = tuple(ip_network(value) for value in ("3.64.89.224/32",))


def _is_pawapay_source(request: Request) -> bool:
    if request.client is None:
        return False
    try:
        source = ip_address(request.client.host)
    except ValueError:
        return False
    return any(source in network for network in _PAWAPAY_CALLBACK_NETWORKS)


@router.post("/webhooks/pawapay/deposits")
async def receive_deposit_callback(
    payload: DepositCallback,
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict[str, str | bool]:
    if not _is_pawapay_source(request):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Callback source is not authorized.",
        )

    transaction = await session.scalar(
        select(Transaction).where(Transaction.provider_deposit_id == payload.deposit_id)
    )
    if transaction is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Payment not found.",
        )

    if transaction.amount != payload.amount or transaction.currency != payload.currency:
        if transaction.state not in {"COMPLETED", "FAILED"}:
            transaction.state = "NEEDS_REVIEW"
        await record_audit_event(
            session,
            agent_run_id=None,
            actor_type="system",
            actor_id=None,
            action="payment.callback",
            resource_type="transaction",
            resource_id=transaction.id,
            outcome="denied",
            details={"reason": "amount_or_currency_mismatch"},
        )
        return {"accepted": True, "applied": False, "state": transaction.state}

    try:
        await record_provider_event(
            session,
            transaction=transaction,
            source="callback",
            provider_status=payload.status,
        )
    except ValueError:
        await record_audit_event(
            session,
            agent_run_id=None,
            actor_type="system",
            actor_id=None,
            action="payment.callback",
            resource_type="transaction",
            resource_id=transaction.id,
            outcome="denied",
            details={"reason": "invalid_state_transition"},
        )
        return {"accepted": True, "applied": False, "state": transaction.state}

    await record_audit_event(
        session,
        agent_run_id=None,
        actor_type="system",
        actor_id=None,
        action="payment.callback",
        resource_type="transaction",
        resource_id=transaction.id,
        outcome="recorded",
        details={"provider_status": payload.status},
    )
    return {"accepted": True, "applied": True, "state": transaction.state}


@router.post("/webhooks/pawapay/refunds", status_code=501)
async def receive_refund_callback() -> None:
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail="Refund callback processing is not configured.",
    )
