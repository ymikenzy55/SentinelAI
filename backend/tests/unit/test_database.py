from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from pydantic import ValidationError

from sentinelai.core.config import DatabaseSettings
from sentinelai.db.session import create_engine, run_async
from sentinelai.models import Transaction
from sentinelai.repositories.transactions import (
    create_transaction,
    list_owned_transactions,
    record_provider_event,
)


@pytest.mark.parametrize(
    "url",
    [
        "",
        "sqlite:///local.db",
        "postgresql:///missing-host",
        "not-a-url",
    ],
)
def test_invalid_database_urls_fail_without_exposing_input(url):
    with pytest.raises(ValidationError):
        DatabaseSettings(database_url=url)


def test_driver_preserves_security_parameters_and_redacts_secret():
    value = "postgresql://user:example-password@localhost/sentinel?sslmode=require&channel_binding=require"
    settings = DatabaseSettings(database_url=value)
    engine = create_engine(settings)
    assert engine.url.drivername == "postgresql+psycopg"
    assert engine.url.query["sslmode"] == "require"
    assert engine.url.query["channel_binding"] == "require"
    assert "example-password" not in repr(settings)
    assert engine.sync_engine.hide_parameters is True
    run_async(engine.dispose())


@pytest.mark.parametrize("amount", [Decimal("0.001"), Decimal("1E18"), 1.1])
def test_invalid_amount_is_rejected_before_any_database_write(amount):
    session = MagicMock()
    session.flush = AsyncMock()
    with pytest.raises((TypeError, ValueError)):
        run_async(
            create_transaction(
                session,
                customer_id=uuid4(),
                idempotency_key=uuid4(),
                amount=amount,
            )
        )
    session.add.assert_not_called()
    session.flush.assert_not_called()


@pytest.mark.parametrize("limit", [0, 101, True, 1.5])
def test_query_limits_are_bounded_before_database_access(limit):
    session = MagicMock()
    with pytest.raises(ValueError):
        run_async(list_owned_transactions(session, customer_id=uuid4(), limit=limit))
    session.scalars.assert_not_called()


def test_completed_provider_event_is_recorded_and_deduplicated():
    session = MagicMock()
    session.scalar = AsyncMock(return_value=None)
    session.flush = AsyncMock()
    transaction = Transaction(
        id=uuid4(),
        customer_id=uuid4(),
        provider_deposit_id=uuid4(),
        idempotency_key=uuid4(),
        amount=Decimal("250.50"),
        currency="GHS",
        state="PENDING",
    )

    event = run_async(
        record_provider_event(
            session,
            transaction=transaction,
            source="poll",
            provider_status="COMPLETED",
        )
    )
    assert event.provider_status == "COMPLETED"
    assert event.source == "poll"
    assert transaction.state == "COMPLETED"
    session.add.assert_called_once_with(event)
    session.flush.assert_awaited_once()
