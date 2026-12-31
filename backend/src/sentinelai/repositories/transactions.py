from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from sentinelai.domain.transaction_rules import (
    map_provider_status_to_internal_state,
    validate_amount,
    validate_state_transition,
)
from sentinelai.models import PaymentEvent, Transaction


async def create_transaction(
    session: AsyncSession,
    *,
    customer_id: UUID,
    idempotency_key: UUID,
    amount: Decimal,
    currency: str = "GHS",
) -> Transaction:
    """Caller owns commit/rollback; must commit before initiating a provider request."""
    validate_amount(amount, currency)
    if amount >= Decimal("1000000000000000000"):
        raise ValueError("Amount exceeds the database representation limit.")
    transaction = Transaction(
        customer_id=customer_id,
        idempotency_key=idempotency_key,
        amount=amount,
        currency=currency,
    )
    session.add(transaction)
    await session.flush()
    return transaction


async def get_owned_transaction(
    session: AsyncSession,
    *,
    customer_id: UUID,
    transaction_id: UUID,
) -> Transaction | None:
    """Customer ID must come from authenticated backend context, never an LLM."""
    return await session.scalar(
        select(Transaction).where(
            Transaction.id == transaction_id,
            Transaction.customer_id == customer_id,
        )
    )


async def list_owned_transactions(
    session: AsyncSession,
    *,
    customer_id: UUID,
    limit: int = 20,
) -> list[Transaction]:
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100.")
    result = await session.scalars(
        select(Transaction)
        .where(
            Transaction.customer_id == customer_id,
        )
        .order_by(Transaction.created_at.desc(), Transaction.id)
        .limit(limit)
    )
    return list(result)


async def record_provider_event(
    session: AsyncSession,
    *,
    transaction: Transaction,
    source: str,
    provider_status: str,
) -> PaymentEvent:
    """Record and apply a provider status; caller owns commit/rollback."""
    if source not in {"poll", "callback"}:
        raise ValueError("Event source must be poll or callback.")
    if not isinstance(provider_status, str):
        raise TypeError("Provider status must be a string.")

    target_state = map_provider_status_to_internal_state(provider_status)
    target_state = validate_state_transition(transaction.state, target_state)
    event_key = f"{source}:{transaction.id}:{provider_status}"
    if len(event_key) > 128:
        raise ValueError("Payment event key is too long.")

    existing = await session.scalar(
        select(PaymentEvent).where(PaymentEvent.event_key == event_key)
    )
    if existing is not None:
        return existing

    event = PaymentEvent(
        transaction_id=transaction.id,
        event_key=event_key,
        source=source,
        provider_status=provider_status,
    )
    session.add(event)
    transaction.state = target_state
    await session.flush()
    return event
