import asyncio
from decimal import Decimal
from uuid import uuid4

from sentinelai.core.config import AuthSettings
from sentinelai.core.security import create_access_token, hash_password
from sentinelai.models import User
from sentinelai.repositories.support_records import create_dispute
from sentinelai.repositories.transactions import create_transaction

AUTH_SETTINGS = AuthSettings(
    auth_secret_key="test-only-secret-key-with-at-least-32-bytes",
)


def test_conversations_and_disputes_are_customer_scoped(api):
    async def seed():
        async with api.sessions() as session:
            owner = User(
                id=uuid4(),
                email="support-owner@example.com",
                password_hash=hash_password("correct horse battery"),
            )
            other = User(
                id=uuid4(),
                email="support-other@example.com",
                password_hash=hash_password("correct horse battery"),
            )
            session.add_all([owner, other])
            await session.flush()
            transaction = await create_transaction(
                session,
                customer_id=owner.id,
                idempotency_key=uuid4(),
                amount=Decimal("8.25"),
            )
            dispute = await create_dispute(
                session,
                customer_id=owner.id,
                transaction_id=transaction.id,
                idempotency_key=uuid4(),
                category="payment_missing",
                description="Synthetic API test dispute.",
            )
            await session.commit()
            return owner.id, other.id, dispute.id

    owner_id, other_id, dispute_id = asyncio.run(seed())
    owner_headers = {
        "Authorization": f"Bearer {create_access_token(owner_id, AUTH_SETTINGS)}"
    }
    other_headers = {
        "Authorization": f"Bearer {create_access_token(other_id, AUTH_SETTINGS)}"
    }

    started = api.client.post("/api/v1/conversations", headers=owner_headers)
    assert started.status_code == 201
    conversation_id = started.json()["id"]
    details = api.client.get(
        f"/api/v1/conversations/{conversation_id}", headers=owner_headers
    )
    assert details.status_code == 200
    assert details.json()["messages"] == []
    assert (
        api.client.get(
            f"/api/v1/conversations/{conversation_id}", headers=other_headers
        ).status_code
        == 404
    )

    disputes = api.client.get("/api/v1/disputes", headers=owner_headers)
    assert disputes.status_code == 200
    assert [item["id"] for item in disputes.json()] == [str(dispute_id)]
    assert (
        api.client.get(
            f"/api/v1/disputes/{dispute_id}", headers=other_headers
        ).status_code
        == 404
    )
