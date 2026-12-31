import hashlib
from ipaddress import ip_address, ip_network
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from sentinelai.api.dependencies import (
    get_pawapay_callback_settings,
    get_session,
)
from sentinelai.core.config import PawaPayCallbackSettings
from sentinelai.integrations.pawapay.callback_signatures import (
    InvalidPawaPaySignature,
    PawaPayKeysUnavailable,
)
from sentinelai.integrations.pawapay.schemas import DepositCallback, RefundCallback
from sentinelai.models import Transaction
from sentinelai.repositories.refunds import apply_refund_callback
from sentinelai.repositories.support_records import record_audit_event
from sentinelai.repositories.transactions import record_provider_event

router = APIRouter()

_PAWAPAY_CALLBACK_NETWORKS = tuple(ip_network(value) for value in ("3.64.89.224/32",))
_MAX_CALLBACK_BYTES = 1_048_576


def _is_pawapay_source(request: Request) -> bool:
    if request.client is None:
        return False
    try:
        source = ip_address(request.client.host)
    except ValueError:
        return False
    return any(source in network for network in _PAWAPAY_CALLBACK_NETWORKS)


async def _read_callback_body(request: Request) -> bytes:
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > _MAX_CALLBACK_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail="Callback payload is too large.",
            )
    return bytes(body)


async def _verify_callback(
    request: Request,
    *,
    raw_body: bytes,
    callback_url: str,
) -> None:
    verifier = request.app.state.pawapay_callback_verifier
    try:
        await verifier.verify(
            request,
            raw_body=raw_body,
            callback_url=callback_url,
        )
    except InvalidPawaPaySignature:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Callback signature is invalid.",
        ) from None
    except PawaPayKeysUnavailable:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Callback verification is temporarily unavailable.",
        ) from None


def _parse_callback(model: type[DepositCallback] | type[RefundCallback], body: bytes):
    try:
        return model.model_validate_json(body)
    except ValidationError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid callback payload.",
        ) from None


@router.post("/webhooks/pawapay/deposits")
async def receive_deposit_callback(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[
        PawaPayCallbackSettings, Depends(get_pawapay_callback_settings)
    ],
) -> dict[str, str | bool]:
    if not _is_pawapay_source(request):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Callback source is not authorized.",
        )
    raw_body = await _read_callback_body(request)
    await _verify_callback(
        request,
        raw_body=raw_body,
        callback_url=settings.pawapay_deposit_callback_url,
    )
    payload = _parse_callback(DepositCallback, raw_body)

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


@router.post("/webhooks/pawapay/refunds")
async def receive_refund_callback(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[
        PawaPayCallbackSettings, Depends(get_pawapay_callback_settings)
    ],
) -> dict[str, str | bool]:
    if not _is_pawapay_source(request):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Callback source is not authorized.",
        )
    raw_body = await _read_callback_body(request)
    await _verify_callback(
        request,
        raw_body=raw_body,
        callback_url=settings.pawapay_refund_callback_url,
    )
    payload = _parse_callback(RefundCallback, raw_body)
    refund, applied, reason = await apply_refund_callback(
        session,
        provider_refund_id=payload.refund_id,
        amount=payload.amount,
        currency=payload.currency,
        provider_status=payload.status,
        callback_digest=hashlib.sha256(raw_body).hexdigest(),
    )
    if refund is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Refund not found.",
        )

    if reason is not None:
        await record_audit_event(
            session,
            agent_run_id=None,
            actor_type="system",
            actor_id=None,
            action="refund.callback",
            resource_type="refund",
            resource_id=refund.id,
            outcome="denied",
            details={"reason": reason, "provider_status": payload.status},
        )
    elif applied:
        await record_audit_event(
            session,
            agent_run_id=None,
            actor_type="system",
            actor_id=None,
            action="refund.callback",
            resource_type="refund",
            resource_id=refund.id,
            outcome="recorded",
            details={"provider_status": payload.status},
        )
    return {"accepted": True, "applied": applied, "state": refund.status}
