from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from sentinelai.api.dependencies import (
    get_current_user,
    get_pawapay_client,
    get_session,
)
from sentinelai.api.rate_limiting import enforce_payment_rate_limit
from sentinelai.api.schemas import (
    PaymentInitiationResponse,
    PaymentRequest,
    TransactionResponse,
)
from sentinelai.integrations.pawapay.client import PawaPayClient, PawaPayError
from sentinelai.models import Transaction, User
from sentinelai.repositories.transactions import (
    create_transaction,
    get_owned_transaction,
    list_owned_transactions,
)

router = APIRouter()


@router.post(
    "/payments",
    response_model=PaymentInitiationResponse,
    dependencies=[Depends(enforce_payment_rate_limit)],
)
async def initiate_payment(
    payload: PaymentRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    customer: Annotated[User, Depends(get_current_user)],
    pawapay: Annotated[PawaPayClient, Depends(get_pawapay_client)],
    idempotency_key: Annotated[UUID, Header(alias="Idempotency-Key")],
) -> PaymentInitiationResponse:
    existing = await session.scalar(
        select(Transaction).where(
            Transaction.customer_id == customer.id,
            Transaction.idempotency_key == idempotency_key,
        )
    )
    if existing is not None:
        return PaymentInitiationResponse(
            transaction=TransactionResponse.model_validate(existing),
            provider_status="ALREADY_RECORDED",
        )

    try:
        async with session.begin_nested():
            transaction = await create_transaction(
                session,
                customer_id=customer.id,
                idempotency_key=idempotency_key,
                amount=Decimal(payload.amount),
                currency=payload.currency,
            )
    except IntegrityError:
        existing = await session.scalar(
            select(Transaction).where(
                Transaction.customer_id == customer.id,
                Transaction.idempotency_key == idempotency_key,
            )
        )
        if existing is None:
            raise
        return PaymentInitiationResponse(
            transaction=TransactionResponse.model_validate(existing),
            provider_status="ALREADY_RECORDED",
        )
    await session.commit()
    await session.refresh(transaction)

    try:
        acknowledgement = await pawapay.initiate_deposit(
            deposit_id=transaction.provider_deposit_id,
            amount=transaction.amount,
            currency=transaction.currency,
            provider=payload.provider,
            phone_number=payload.phone_number,
        )
    except PawaPayError:
        transaction.state = "NEEDS_REVIEW"
        await session.commit()
        await session.refresh(transaction)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={
                "message": "Payment status is being reconciled.",
                "transaction_id": str(transaction.id),
            },
        ) from None

    if acknowledgement.status == "ACCEPTED":
        transaction.state = "SUBMITTED"
    elif acknowledgement.status == "REJECTED":
        transaction.state = "FAILED"
    else:
        transaction.state = "NEEDS_REVIEW"
    await session.commit()
    await session.refresh(transaction)
    return PaymentInitiationResponse(
        transaction=TransactionResponse.model_validate(transaction),
        provider_status=acknowledgement.status,
    )


@router.get("/transactions", response_model=list[TransactionResponse])
async def read_transactions(
    customer: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[Transaction]:
    return await list_owned_transactions(session, customer_id=customer.id, limit=limit)


@router.get("/transactions/{transaction_id}", response_model=TransactionResponse)
async def read_transaction(
    transaction_id: UUID,
    customer: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Transaction:
    transaction = await get_owned_transaction(
        session, customer_id=customer.id, transaction_id=transaction_id
    )
    if transaction is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transaction not found.",
        )
    return transaction
