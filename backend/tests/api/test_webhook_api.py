import asyncio
from decimal import Decimal
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from sentinelai.core.security import hash_password
from sentinelai.models import PaymentEvent, Transaction, User


def test_deposit_callback_requires_provider_source_and_is_idempotent(api):
    async def seed():
        async with api.sessions() as session:
            user = User(
                id=uuid4(),
                email="callback@example.com",
                password_hash=hash_password("correct horse battery"),
            )
            transaction = Transaction(
                customer_id=user.id,
                provider_deposit_id=uuid4(),
                idempotency_key=uuid4(),
                amount=Decimal("10.00"),
                currency="GHS",
                state="SUBMITTED",
            )
            session.add(user)
            session.add(transaction)
            await session.commit()
            return transaction.provider_deposit_id, transaction.id

    deposit_id, transaction_id = asyncio.run(seed())
    callback = {
        "depositId": str(deposit_id),
        "status": "COMPLETED",
        "amount": "10.00",
        "currency": "GHS",
    }

    spoofed = api.client.post(
        "/api/v1/webhooks/pawapay/deposits",
        json=callback,
        headers={"X-Forwarded-For": "3.64.89.224"},
    )
    assert spoofed.status_code == 403

    with TestClient(api.client.app, client=("3.64.89.224", 1234)) as provider_client:
        first = provider_client.post("/api/v1/webhooks/pawapay/deposits", json=callback)
        replay = provider_client.post(
            "/api/v1/webhooks/pawapay/deposits", json=callback
        )
    assert first.status_code == replay.status_code == 200
    assert first.json() == {"accepted": True, "applied": True, "state": "COMPLETED"}
    assert replay.json()["state"] == "COMPLETED"

    async def verify():
        async with api.sessions() as session:
            transaction = await session.get(Transaction, transaction_id)
            event_count = await session.scalar(
                select(func.count(PaymentEvent.id)).where(
                    PaymentEvent.transaction_id == transaction_id
                )
            )
            return transaction.state, event_count

    state, event_count = asyncio.run(verify())
    assert state == "COMPLETED"
    assert event_count == 1


def test_callback_amount_mismatch_never_marks_payment_completed(api):
    async def seed():
        async with api.sessions() as session:
            user = User(
                id=uuid4(),
                email="mismatch@example.com",
                password_hash=hash_password("correct horse battery"),
            )
            transaction = Transaction(
                customer_id=user.id,
                provider_deposit_id=uuid4(),
                idempotency_key=uuid4(),
                amount=Decimal("10.00"),
                currency="GHS",
                state="SUBMITTED",
            )
            session.add_all([user, transaction])
            await session.commit()
            return transaction.provider_deposit_id, transaction.id

    deposit_id, transaction_id = asyncio.run(seed())
    with TestClient(api.client.app, client=("3.64.89.224", 1234)) as provider_client:
        response = provider_client.post(
            "/api/v1/webhooks/pawapay/deposits",
            json={
                "depositId": str(deposit_id),
                "status": "COMPLETED",
                "amount": "11.00",
                "currency": "GHS",
            },
        )
    assert response.status_code == 200
    assert response.json() == {
        "accepted": True,
        "applied": False,
        "state": "NEEDS_REVIEW",
    }

    async def verify_state():
        async with api.sessions() as session:
            transaction = await session.get(Transaction, transaction_id)
            return transaction.state

    assert asyncio.run(verify_state()) == "NEEDS_REVIEW"
