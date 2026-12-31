import asyncio
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from sentinelai.agents.schemas import VerificationResult
from sentinelai.models import (
    Dispute,
)
from sentinelai.repositories.support_records import (
    append_message,
    create_dispute,
    finish_agent_run,
    record_audit_event,
    record_verification,
)


def test_dispute_creation_is_customer_scoped_and_idempotent():
    customer_id, transaction_id, key = uuid4(), uuid4(), uuid4()
    existing = Dispute(
        customer_id=customer_id,
        transaction_id=transaction_id,
        idempotency_key=key,
        category="payment_missing",
        description="Synthetic test",
    )
    session = MagicMock()
    session.scalar = AsyncMock(side_effect=[transaction_id, existing])
    session.flush = AsyncMock()

    result = asyncio.run(
        create_dispute(
            session,
            customer_id=customer_id,
            transaction_id=transaction_id,
            idempotency_key=key,
            category="payment_missing",
            description="Synthetic test",
        )
    )

    assert result is existing
    session.add.assert_not_called()
    session.flush.assert_not_awaited()


def test_dispute_creation_denies_unowned_transaction():
    session = MagicMock()
    session.scalar = AsyncMock(return_value=None)
    session.flush = AsyncMock()
    result = asyncio.run(
        create_dispute(
            session,
            customer_id=uuid4(),
            transaction_id=uuid4(),
            idempotency_key=uuid4(),
            category="payment_missing",
            description="Synthetic test",
        )
    )
    assert result is None
    session.add.assert_not_called()


def test_append_message_does_not_access_another_customers_conversation():
    session = MagicMock()
    session.scalar = AsyncMock(return_value=None)
    session.flush = AsyncMock()
    result = asyncio.run(
        append_message(
            session,
            customer_id=uuid4(),
            conversation_id=uuid4(),
            sequence_number=1,
            role="customer",
            content="Synthetic test.",
        )
    )
    assert result is None
    session.add.assert_not_called()
    session.flush.assert_not_awaited()


def test_append_message_rejects_invalid_content_before_database_access():
    session = MagicMock()
    with pytest.raises(ValueError, match="must not be empty"):
        asyncio.run(
            append_message(
                session,
                customer_id=uuid4(),
                conversation_id=uuid4(),
                sequence_number=1,
                role="customer",
                content=" ",
            )
        )
    session.scalar.assert_not_called()


def test_verification_log_requires_owned_agent_run():
    session = MagicMock()
    session.scalar = AsyncMock(return_value=None)
    session.flush = AsyncMock()
    result = asyncio.run(
        record_verification(
            session,
            customer_id=uuid4(),
            agent_run_id=uuid4(),
            result=VerificationResult(
                decision="approved",
                reason="Synthetic.",
                feedback=[],
                unsupported_claims=[],
                risk_indicators=[],
            ),
        )
    )
    assert result is None
    session.add.assert_not_called()
    session.flush.assert_not_awaited()


def test_agent_run_finishes_with_allowlisted_status_and_safe_code():
    run = MagicMock(status="RUNNING")
    session = MagicMock()
    session.scalar = AsyncMock(return_value=run)
    session.flush = AsyncMock()
    result = asyncio.run(
        finish_agent_run(
            session,
            customer_id=uuid4(),
            agent_run_id=uuid4(),
            status="FAILED",
            error_code="provider_unavailable",
        )
    )
    assert result is run
    assert run.status == "FAILED"
    assert run.error_code == "provider_unavailable"
    session.flush.assert_awaited_once()


def test_agent_run_rejects_raw_exception_error_text():
    with pytest.raises(ValueError, match="safe short code"):
        asyncio.run(
            finish_agent_run(
                MagicMock(),
                customer_id=uuid4(),
                agent_run_id=uuid4(),
                status="FAILED",
                error_code="API key secret content",
            )
        )


@pytest.mark.parametrize(
    "values",
    [
        {"actor_type": "anonymous", "outcome": "allowed"},
        {"actor_type": "customer", "outcome": "execute"},
    ],
)
def test_audit_log_rejects_unknown_actor_or_outcome(values):
    with pytest.raises(ValueError):
        asyncio.run(
            record_audit_event(
                MagicMock(),
                agent_run_id=None,
                actor_type=values["actor_type"],
                actor_id=None,
                action="transaction.read",
                resource_type="transaction",
                resource_id=uuid4(),
                outcome=values["outcome"],
                details={},
            )
        )
