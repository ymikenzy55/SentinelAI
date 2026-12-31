from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from sentinelai.domain.transaction_rules import (
    amounts_match,
    map_provider_status_to_internal_state,
)
from sentinelai.integrations.pawapay.client import PawaPayClient, PawaPayError
from sentinelai.integrations.pawapay.schemas import DepositFound
from sentinelai.repositories.transactions import (
    get_owned_transaction,
    list_owned_transactions,
    record_provider_event,
)


class AgentToolError(Exception):
    """Safe purpose-built agent tool error."""


class UnauthorizedTransactionAccess(AgentToolError):
    pass


class TransactionToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    transaction_id: UUID


class TransactionListInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    limit: int = Field(default=20, ge=1, le=100)


class TransactionSummary(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    transaction_id: UUID
    provider_deposit_id: UUID
    amount: Decimal
    currency: Literal["GHS"]
    state: str


class TransactionListResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    transactions: list[TransactionSummary]


class PaymentStatusResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    transaction_id: UUID
    lookup_status: Literal["FOUND", "NOT_FOUND"]
    provider_status: str | None = None
    internal_state: str
    amount_matches: bool | None = None
    currency_matches: bool | None = None


class PaymentInvestigationTools:
    def __init__(
        self,
        session: AsyncSession,
        *,
        customer_id: UUID,
        pawapay: PawaPayClient,
    ) -> None:
        self._session = session
        self._customer_id = customer_id
        self._pawapay = pawapay

    async def get_customer_transactions(
        self, arguments: TransactionListInput
    ) -> TransactionListResult:
        if not isinstance(arguments, TransactionListInput):
            raise TypeError("arguments must be TransactionListInput.")
        records = await list_owned_transactions(
            self._session,
            customer_id=self._customer_id,
            limit=arguments.limit,
        )
        return TransactionListResult(
            transactions=[
                TransactionSummary(
                    transaction_id=record.id,
                    provider_deposit_id=record.provider_deposit_id,
                    amount=record.amount,
                    currency=record.currency,
                    state=record.state,
                )
                for record in records
            ]
        )

    async def get_transaction_details(
        self, arguments: TransactionToolInput
    ) -> TransactionSummary:
        if not isinstance(arguments, TransactionToolInput):
            raise TypeError("arguments must be TransactionToolInput.")
        record = await get_owned_transaction(
            self._session,
            customer_id=self._customer_id,
            transaction_id=arguments.transaction_id,
        )
        if record is None:
            raise UnauthorizedTransactionAccess(
                "Transaction is unavailable for this customer."
            )
        return TransactionSummary(
            transaction_id=record.id,
            provider_deposit_id=record.provider_deposit_id,
            amount=record.amount,
            currency=record.currency,
            state=record.state,
        )

    async def verify_payment_status(
        self, arguments: TransactionToolInput
    ) -> PaymentStatusResult:
        if not isinstance(arguments, TransactionToolInput):
            raise TypeError("arguments must be TransactionToolInput.")
        record = await get_owned_transaction(
            self._session,
            customer_id=self._customer_id,
            transaction_id=arguments.transaction_id,
        )
        if record is None:
            raise UnauthorizedTransactionAccess(
                "Transaction is unavailable for this customer."
            )

        try:
            result = await self._pawapay.get_deposit(record.provider_deposit_id)
        except PawaPayError as error:
            raise AgentToolError(
                "Payment provider verification is unavailable."
            ) from error

        if not isinstance(result, DepositFound):
            return PaymentStatusResult(
                transaction_id=record.id,
                lookup_status="NOT_FOUND",
                provider_status=None,
                internal_state=record.state,
                amount_matches=None,
                currency_matches=None,
            )

        amount_matches = False
        currency_matches = False
        try:
            amount_matches = amounts_match(record.amount, result.data.amount)
        except (TypeError, ValueError):
            amount_matches = False
        currency_matches = record.currency == result.data.currency

        await record_provider_event(
            self._session,
            transaction=record,
            source="poll",
            provider_status=result.data.status,
        )
        return PaymentStatusResult(
            transaction_id=record.id,
            lookup_status="FOUND",
            provider_status=result.data.status,
            internal_state=map_provider_status_to_internal_state(result.data.status),
            amount_matches=amount_matches,
            currency_matches=currency_matches,
        )
