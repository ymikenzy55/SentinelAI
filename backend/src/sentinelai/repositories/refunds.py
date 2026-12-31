"""Persistence operations for manually tracked and provider-confirmed refunds."""

from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from sentinelai.models import Refund, RefundEvent, Transaction


class RefundRegistrationError(ValueError):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


async def register_refund(
    session: AsyncSession,
    *,
    transaction_id: UUID,
    idempotency_key: UUID,
    amount: Decimal,
) -> Refund:
    existing = await session.scalar(
        select(Refund).where(Refund.idempotency_key == idempotency_key)
    )
    if existing is not None:
        if existing.transaction_id != transaction_id or existing.amount != amount:
            raise RefundRegistrationError("idempotency_conflict")
        return existing

    transaction = await session.scalar(
        select(Transaction).where(Transaction.id == transaction_id).with_for_update()
    )
    if transaction is None:
        raise RefundRegistrationError("transaction_not_found")
    if transaction.state != "COMPLETED":
        raise RefundRegistrationError("transaction_not_completed")

    in_progress = await session.scalar(
        select(Refund.id).where(
            Refund.transaction_id == transaction_id,
            Refund.status.in_(("REGISTERED", "PENDING", "NEEDS_REVIEW")),
        )
    )
    if in_progress is not None:
        raise RefundRegistrationError("refund_in_progress")

    reserved_amount = await session.scalar(
        select(func.coalesce(func.sum(Refund.amount), 0)).where(
            Refund.transaction_id == transaction_id,
            Refund.status != "FAILED",
        )
    )
    if reserved_amount + amount > transaction.amount:
        raise RefundRegistrationError("refund_exceeds_remaining_amount")

    refund = Refund(
        customer_id=transaction.customer_id,
        transaction_id=transaction.id,
        idempotency_key=idempotency_key,
        amount=amount,
        currency=transaction.currency,
        status="REGISTERED",
    )
    session.add(refund)
    await session.flush()
    return refund


async def apply_refund_callback(
    session: AsyncSession,
    *,
    provider_refund_id: UUID,
    amount: Decimal,
    currency: str,
    provider_status: str,
    callback_digest: str,
) -> tuple[Refund | None, bool, str | None]:
    refund = await session.scalar(
        select(Refund)
        .where(Refund.provider_refund_id == provider_refund_id)
        .with_for_update()
    )
    if refund is None:
        return None, False, None

    duplicate = await session.scalar(
        select(RefundEvent.id).where(RefundEvent.callback_digest == callback_digest)
    )
    if duplicate is not None:
        return refund, False, None

    mismatch = amount != refund.amount or currency != refund.currency
    expected_status = (
        provider_status if provider_status in {"COMPLETED", "FAILED"} else None
    )
    if mismatch:
        reason = "amount_or_currency_mismatch"
        refund.status = "NEEDS_REVIEW"
    elif expected_status is None:
        reason = "unknown_provider_status"
        refund.status = "NEEDS_REVIEW"
    elif refund.status in {"COMPLETED", "FAILED"} and refund.status != expected_status:
        reason = "conflicting_terminal_status"
        refund.status = "NEEDS_REVIEW"
    else:
        reason = None
        refund.status = expected_status

    session.add(
        RefundEvent(
            refund_id=refund.id,
            callback_digest=callback_digest,
            provider_status=provider_status,
        )
    )
    await session.flush()
    return refund, reason is None, reason
