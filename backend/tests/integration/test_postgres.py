"""Real PostgreSQL tests: an outer transaction rolls back every synthetic row."""

import os
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from sentinelai.agents.schemas import VerificationResult
from sentinelai.core.config import load_database_settings
from sentinelai.db.session import create_engine, run_async
from sentinelai.models import (
    AgentRun,
    AuditLog,
    Conversation,
    Dispute,
    Message,
    PaymentEvent,
    Transaction,
    User,
    VerificationLog,
)
from sentinelai.repositories.support_records import (
    append_message,
    close_conversation,
    create_agent_run,
    create_conversation,
    create_dispute,
    finish_agent_run,
    record_audit_event,
    record_verification,
)
from sentinelai.repositories.transactions import (
    create_transaction,
    get_owned_transaction,
    list_owned_transactions,
)

pytestmark = pytest.mark.skipif(
    os.getenv("SENTINELAI_RUN_DATABASE_TESTS") != "1",
    reason="Real PostgreSQL test requires explicit opt-in and migrated database.",
)


def run_scenario(scenario):
    async def run():
        engine = create_engine(
            load_database_settings(Path(__file__).resolve().parents[3] / ".env")
        )
        owner_id, other_id = uuid4(), uuid4()
        try:
            async with engine.connect() as connection:
                outer = await connection.begin()
                try:
                    async with AsyncSession(
                        bind=connection,
                        join_transaction_mode="create_savepoint",
                        expire_on_commit=False,
                    ) as session:
                        session.add_all(
                            [
                                User(
                                    id=owner_id,
                                    email=f"{owner_id}@example.invalid",
                                    password_hash="synthetic-test-only",
                                ),
                                User(
                                    id=other_id,
                                    email=f"{other_id}@example.invalid",
                                    password_hash="synthetic-test-only",
                                ),
                            ]
                        )
                        await session.flush()
                        await scenario(session, owner_id, other_id)
                        await session.commit()
                finally:
                    await outer.rollback()
                # Prove that even an inner commit left no synthetic users behind.
                assert (
                    await connection.scalar(
                        select(User.id).where(User.id.in_([owner_id, other_id]))
                    )
                    is None
                )
        finally:
            await engine.dispose()

    run_async(run())


def test_round_trip_and_customer_isolation():
    async def scenario(session, owner, other):
        record = await create_transaction(
            session,
            customer_id=owner,
            idempotency_key=uuid4(),
            amount=Decimal("250.50"),
        )
        transaction_id = record.id
        session.expire_all()
        found = await get_owned_transaction(
            session, customer_id=owner, transaction_id=transaction_id
        )
        assert found.amount == Decimal("250.50")
        assert found.created_at.tzinfo is not None
        assert found.state == "CREATED"
        assert (
            await get_owned_transaction(
                session, customer_id=other, transaction_id=transaction_id
            )
            is None
        )
        assert await list_owned_transactions(session, customer_id=other) == []
        assert len(await list_owned_transactions(session, customer_id=owner)) == 1

    run_scenario(scenario)


def test_idempotency_key_is_unique_per_customer():
    async def scenario(session, owner, other):
        key = uuid4()
        await create_transaction(
            session, customer_id=owner, idempotency_key=key, amount=Decimal("1")
        )
        with pytest.raises(IntegrityError):
            async with session.begin_nested():
                await create_transaction(
                    session, customer_id=owner, idempotency_key=key, amount=Decimal("2")
                )
        await create_transaction(
            session, customer_id=other, idempotency_key=key, amount=Decimal("1")
        )

    run_scenario(scenario)


def test_database_checks_reject_invalid_amount_and_currency():
    async def scenario(session, owner, other):
        for amount, currency in [(Decimal("-1"), "GHS"), (Decimal("1"), "USD")]:
            with pytest.raises(IntegrityError):
                async with session.begin_nested():
                    session.add(
                        Transaction(
                            customer_id=owner,
                            idempotency_key=uuid4(),
                            amount=amount,
                            currency=currency,
                        )
                    )
                    await session.flush()

    run_scenario(scenario)


def test_duplicate_payment_events_are_rejected():
    async def scenario(session, owner, other):
        record = await create_transaction(
            session, customer_id=owner, idempotency_key=uuid4(), amount=Decimal("1")
        )
        key = str(uuid4())
        session.add(
            PaymentEvent(
                transaction_id=record.id,
                event_key=key,
                source="poll",
                provider_status="COMPLETED",
            )
        )
        await session.flush()
        with pytest.raises(IntegrityError):
            async with session.begin_nested():
                session.add(
                    PaymentEvent(
                        transaction_id=record.id,
                        event_key=key,
                        source="poll",
                        provider_status="COMPLETED",
                    )
                )
                await session.flush()

    run_scenario(scenario)


def test_provider_id_is_unique_and_customer_foreign_key_enforced():
    async def scenario(session, owner, other):
        record = await create_transaction(
            session, customer_id=owner, idempotency_key=uuid4(), amount=Decimal("1")
        )
        with pytest.raises(IntegrityError):
            async with session.begin_nested():
                session.add(
                    Transaction(
                        customer_id=other,
                        provider_deposit_id=record.provider_deposit_id,
                        idempotency_key=uuid4(),
                        amount=Decimal("1"),
                        currency="GHS",
                    )
                )
                await session.flush()
        with pytest.raises(IntegrityError):
            async with session.begin_nested():
                await create_transaction(
                    session,
                    customer_id=uuid4(),
                    idempotency_key=uuid4(),
                    amount=Decimal("1"),
                )

    run_scenario(scenario)


def test_support_records_round_trip_and_idempotency():
    async def scenario(session, owner, other):
        transaction = await create_transaction(
            session,
            customer_id=owner,
            idempotency_key=uuid4(),
            amount=Decimal("10.00"),
        )
        dispute_key = uuid4()
        dispute = await create_dispute(
            session,
            customer_id=owner,
            transaction_id=transaction.id,
            idempotency_key=dispute_key,
            category="payment_missing",
            description="Synthetic integration fixture.",
        )
        duplicate = await create_dispute(
            session,
            customer_id=owner,
            transaction_id=transaction.id,
            idempotency_key=dispute_key,
            category="payment_missing",
            description="Synthetic integration fixture.",
        )
        assert dispute.id == duplicate.id

        conversation = await create_conversation(session, customer_id=owner)
        message = await append_message(
            session,
            customer_id=owner,
            conversation_id=conversation.id,
            sequence_number=1,
            role="customer",
            content="Synthetic integration message.",
        )
        run = await create_agent_run(
            session,
            customer_id=owner,
            conversation_id=conversation.id,
            model_name="synthetic-test-model",
        )
        verification = await record_verification(
            session,
            customer_id=owner,
            agent_run_id=run.id,
            result=VerificationResult(
                decision="approved",
                reason="Synthetic evidence is consistent.",
                feedback=[],
                unsupported_claims=[],
                risk_indicators=[],
            ),
        )
        audit = await record_audit_event(
            session,
            agent_run_id=run.id,
            actor_type="agent",
            actor_id=None,
            action="response.verify",
            resource_type="conversation",
            resource_id=conversation.id,
            outcome="recorded",
            details={"fixture": "synthetic"},
        )
        dispute_id = dispute.id
        conversation_id = conversation.id
        message_id = message.id
        run_id = run.id
        verification_id = verification.id
        audit_id = audit.id
        assert message.role == "customer"
        assert run.status == "RUNNING"
        assert verification.decision == "approved"
        assert audit.outcome == "recorded"

        # A customer cannot append to another user's conversation.
        assert (
            await append_message(
                session,
                customer_id=other,
                conversation_id=conversation.id,
                sequence_number=2,
                role="customer",
                content="Must not be persisted.",
            )
            is None
        )

        session.expire_all()
        assert await session.get(Dispute, dispute_id) is not None
        assert await session.get(Conversation, conversation_id) is not None
        assert await session.get(Message, message_id) is not None
        assert await session.get(AgentRun, run_id) is not None
        assert await session.get(VerificationLog, verification_id) is not None
        assert await session.get(AuditLog, audit_id) is not None
        completed_run = await finish_agent_run(
            session,
            customer_id=owner,
            agent_run_id=run_id,
            status="COMPLETED",
        )
        assert completed_run.status == "COMPLETED"
        assert completed_run.completed_at is not None
        closed = await close_conversation(
            session,
            customer_id=owner,
            conversation_id=conversation_id,
        )
        assert closed.state == "CLOSED"

    run_scenario(scenario)


def test_database_rejects_dispute_for_another_customer_transaction():
    async def scenario(session, owner, other):
        transaction = await create_transaction(
            session,
            customer_id=owner,
            idempotency_key=uuid4(),
            amount=Decimal("10.00"),
        )
        with pytest.raises(IntegrityError):
            async with session.begin_nested():
                session.add(
                    Dispute(
                        customer_id=other,
                        transaction_id=transaction.id,
                        idempotency_key=uuid4(),
                        category="payment_missing",
                        description="Synthetic mismatched owner.",
                    )
                )
                await session.flush()

    run_scenario(scenario)
