import asyncio
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import select

from sentinelai.core.config import AuthSettings
from sentinelai.core.security import create_access_token, hash_password
from sentinelai.integrations.pawapay.client import PawaPayUnavailableError
from sentinelai.integrations.pawapay.schemas import DepositInitiation
from sentinelai.models import Transaction, User
from sentinelai.repositories.transactions import create_transaction

AUTH_SETTINGS = AuthSettings(
    auth_secret_key="test-only-secret-key-with-at-least-32-bytes",
)


class FakePawaPay:
    def __init__(self):
        self.calls = []

    async def initiate_deposit(self, **kwargs):
        self.calls.append(kwargs)
        return DepositInitiation(
            depositId=kwargs["deposit_id"],
            status="ACCEPTED",
            created="2026-03-01T10:00:00Z",
        )


class FailingPawaPay:
    async def initiate_deposit(self, **kwargs):
        raise PawaPayUnavailableError("safe test failure")


def test_transaction_routes_are_owner_scoped_and_payment_idempotent(api):
    async def seed():
        async with api.sessions() as session:
            owner = User(
                email="owner@example.com",
                password_hash=hash_password("correct horse battery"),
            )
            other = User(
                email="other@example.com",
                password_hash=hash_password("correct horse battery"),
            )
            session.add_all([owner, other])
            await session.flush()
            transaction = await create_transaction(
                session,
                customer_id=owner.id,
                idempotency_key=uuid4(),
                amount=Decimal("3.50"),
            )
            await session.commit()
            return owner.id, other.id, transaction.id

    owner_id, other_id, transaction_id = asyncio.run(seed())
    owner_token = create_access_token(owner_id, AUTH_SETTINGS)
    other_token = create_access_token(other_id, AUTH_SETTINGS)
    owner_headers = {"Authorization": f"Bearer {owner_token}"}
    other_headers = {"Authorization": f"Bearer {other_token}"}

    listing = api.client.get("/api/v1/transactions", headers=owner_headers)
    assert listing.status_code == 200
    assert [item["id"] for item in listing.json()] == [str(transaction_id)]
    assert (
        api.client.get(
            f"/api/v1/transactions/{transaction_id}", headers=other_headers
        ).status_code
        == 404
    )
    assert api.client.get("/api/v1/transactions").status_code == 401

    provider = FakePawaPay()
    api.client.app.state.pawapay_client = provider
    key = uuid4()
    request = {
        "amount": "5.00",
        "currency": "GHS",
        "provider": "MTN_GHA",
        "phone_number": "233241234567",
    }
    first = api.client.post(
        "/api/v1/payments",
        json=request,
        headers={**owner_headers, "Idempotency-Key": str(key)},
    )
    assert first.status_code == 200
    assert first.json()["provider_status"] == "ACCEPTED"
    assert first.json()["transaction"]["state"] == "SUBMITTED"
    assert len(provider.calls) == 1

    replay = api.client.post(
        "/api/v1/payments",
        json=request,
        headers={**owner_headers, "Idempotency-Key": str(key)},
    )
    assert replay.status_code == 200
    assert replay.json()["provider_status"] == "ALREADY_RECORDED"
    assert replay.json()["transaction"]["id"] == first.json()["transaction"]["id"]
    assert len(provider.calls) == 1


def test_payment_rejects_bad_amount_without_echoing_input(api):
    registration = api.client.post(
        "/api/v1/auth/register",
        json={
            "email": "invalid-amount@example.com",
            "password": "correct horse battery",
        },
    )
    assert registration.status_code == 201
    token = api.client.post(
        "/api/v1/auth/login",
        json={
            "email": "invalid-amount@example.com",
            "password": "correct horse battery",
        },
    ).json()["access_token"]
    api.client.app.state.pawapay_client = FakePawaPay()
    response = api.client.post(
        "/api/v1/payments",
        json={
            "amount": "0.001",
            "currency": "GHS",
            "provider": "MTN_GHA",
            "phone_number": "233241234567",
        },
        headers={
            "Authorization": f"Bearer {token}",
            "Idempotency-Key": str(uuid4()),
        },
    )
    assert response.status_code == 422
    assert "0.001" not in response.text


def test_provider_failure_preserves_transaction_for_reconciliation(api):
    async def seed():
        async with api.sessions() as session:
            user = User(
                id=uuid4(),
                email="provider-failure@example.com",
                password_hash=hash_password("correct horse battery"),
            )
            session.add(user)
            await session.commit()
            return user.id

    customer_id = asyncio.run(seed())
    api.client.app.state.pawapay_client = FailingPawaPay()
    response = api.client.post(
        "/api/v1/payments",
        json={
            "amount": "5.00",
            "currency": "GHS",
            "provider": "MTN_GHA",
            "phone_number": "233241234567",
        },
        headers={
            "Authorization": (
                f"Bearer {create_access_token(customer_id, AUTH_SETTINGS)}"
            ),
            "Idempotency-Key": str(uuid4()),
        },
    )
    assert response.status_code == 502
    assert response.json()["detail"]["message"] == "Payment status is being reconciled."

    async def verify():
        async with api.sessions() as session:
            transaction = await session.scalar(
                select(Transaction).where(Transaction.customer_id == customer_id)
            )
            return transaction.state

    assert asyncio.run(verify()) == "NEEDS_REVIEW"
