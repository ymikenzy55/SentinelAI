import asyncio
import base64
import hashlib
import json
import time
from datetime import UTC, datetime
from decimal import Decimal
from urllib.parse import urlsplit
from uuid import uuid4

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from sentinelai.core.security import create_access_token, hash_password
from sentinelai.models import (
    PaymentEvent,
    Refund,
    RefundEvent,
    Transaction,
    User,
)


def signed_callback(
    api,
    callback_url: str,
    payload: dict[str, str],
    *,
    include_unknown_signature: bool = False,
    expires_in_seconds: int = 60,
):
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    target = urlsplit(callback_url)
    created = int(time.time())
    expires = created + expires_in_seconds
    content_digest = (
        "sha-512=:"
        + base64.b64encode(hashlib.sha512(body).digest()).decode("ascii")
        + ":"
    )
    signature_date = datetime.fromtimestamp(created, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    components = (
        '("@method" "@authority" "@path" "signature-date" '
        '"content-digest" "content-type")'
    )
    params = (
        f'{components};alg="ecdsa-p256-sha256";keyid="test-key";'
        f"created={created};expires={expires}"
    )
    signature_base = "\n".join(
        (
            '"@method": POST',
            f'"@authority": {target.netloc.lower()}',
            f'"@path": {target.path}',
            f'"signature-date": {signature_date}',
            f'"content-digest": {content_digest}',
            '"content-type": application/json',
            f'"@signature-params": {params}',
        )
    ).encode("utf-8")
    signature = api.callback_private_key.sign(
        signature_base,
        ec.ECDSA(hashes.SHA256()),
    )
    headers = {
        "Content-Type": "application/json",
        "Content-Digest": content_digest,
        "Signature-Date": signature_date,
        "Signature-Input": f"sig-pp={params}",
        "Signature": f"sig-pp=:{base64.b64encode(signature).decode('ascii')}:",
    }
    if include_unknown_signature:
        headers["Signature-Input"] += (
            ', sig-example=("@method");alg="ml-dsa-65";keyid="ignored"'
        )
        headers["Signature"] += ", sig-example=:ignored:"
    return body, headers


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
    body, headers = signed_callback(
        api,
        api.deposit_callback_url,
        callback,
        include_unknown_signature=True,
    )

    spoofed = api.client.post(
        "/api/v1/webhooks/pawapay/deposits",
        content=body,
        headers={**headers, "X-Forwarded-For": "3.64.89.224"},
    )
    assert spoofed.status_code == 403

    with TestClient(api.client.app, client=("3.64.89.224", 1234)) as provider_client:
        first = provider_client.post(
            "/api/v1/webhooks/pawapay/deposits",
            content=body,
            headers=headers,
        )
        replay = provider_client.post(
            "/api/v1/webhooks/pawapay/deposits",
            content=body,
            headers=headers,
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


def test_deposit_callback_rejects_missing_or_tampered_signature(api):
    callback = {
        "depositId": str(uuid4()),
        "status": "COMPLETED",
        "amount": "10.00",
        "currency": "GHS",
    }
    body, headers = signed_callback(api, api.deposit_callback_url, callback)
    changed_body = body.replace(b"10.00", b"11.00")

    with TestClient(api.client.app, client=("3.64.89.224", 1234)) as provider_client:
        unsigned = provider_client.post(
            "/api/v1/webhooks/pawapay/deposits",
            content=body,
        )
        tampered = provider_client.post(
            "/api/v1/webhooks/pawapay/deposits",
            content=changed_body,
            headers=headers,
        )
    assert unsigned.status_code == 401
    assert tampered.status_code == 401


def test_deposit_callback_rejects_expired_signatures(api):
    body, headers = signed_callback(
        api,
        api.deposit_callback_url,
        {
            "depositId": str(uuid4()),
            "status": "COMPLETED",
            "amount": "10.00",
            "currency": "GHS",
        },
        expires_in_seconds=-1,
    )
    with TestClient(api.client.app, client=("3.64.89.224", 1234)) as provider_client:
        response = provider_client.post(
            "/api/v1/webhooks/pawapay/deposits",
            content=body,
            headers=headers,
        )
    assert response.status_code == 401


def test_deposit_callback_amount_mismatch_never_marks_payment_completed(api):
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
    body, headers = signed_callback(
        api,
        api.deposit_callback_url,
        {
            "depositId": str(deposit_id),
            "status": "COMPLETED",
            "amount": "11.00",
            "currency": "GHS",
        },
    )
    with TestClient(api.client.app, client=("3.64.89.224", 1234)) as provider_client:
        response = provider_client.post(
            "/api/v1/webhooks/pawapay/deposits",
            content=body,
            headers=headers,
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


def test_refund_callback_updates_only_a_registered_refund_and_deduplicates(api):
    async def seed():
        async with api.sessions() as session:
            user = User(
                id=uuid4(),
                email="refund-callback@example.com",
                password_hash=hash_password("correct horse battery"),
            )
            transaction = Transaction(
                customer_id=user.id,
                provider_deposit_id=uuid4(),
                idempotency_key=uuid4(),
                amount=Decimal("10.00"),
                currency="GHS",
                state="COMPLETED",
            )
            session.add(user)
            session.add(transaction)
            await session.flush()
            refund = Refund(
                customer_id=user.id,
                transaction_id=transaction.id,
                idempotency_key=uuid4(),
                amount=Decimal("5.00"),
                currency="GHS",
                status="REGISTERED",
            )
            session.add(refund)
            await session.commit()
            return refund.provider_refund_id, refund.id

    provider_refund_id, refund_id = asyncio.run(seed())
    body, headers = signed_callback(
        api,
        api.refund_callback_url,
        {
            "refundId": str(provider_refund_id),
            "status": "COMPLETED",
            "amount": "5.00",
            "currency": "GHS",
        },
    )
    with TestClient(api.client.app, client=("3.64.89.224", 1234)) as provider_client:
        first = provider_client.post(
            "/api/v1/webhooks/pawapay/refunds",
            content=body,
            headers=headers,
        )
        replay = provider_client.post(
            "/api/v1/webhooks/pawapay/refunds",
            content=body,
            headers=headers,
        )
    assert first.json() == {"accepted": True, "applied": True, "state": "COMPLETED"}
    assert replay.json() == {"accepted": True, "applied": False, "state": "COMPLETED"}

    async def verify():
        async with api.sessions() as session:
            refund = await session.get(Refund, refund_id)
            event_count = await session.scalar(
                select(func.count(RefundEvent.id)).where(
                    RefundEvent.refund_id == refund_id
                )
            )
            return refund.status, event_count

    assert asyncio.run(verify()) == ("COMPLETED", 1)

    mismatch_body, mismatch_headers = signed_callback(
        api,
        api.refund_callback_url,
        {
            "refundId": str(provider_refund_id),
            "status": "COMPLETED",
            "amount": "6.00",
            "currency": "GHS",
        },
    )
    with TestClient(api.client.app, client=("3.64.89.224", 1234)) as provider_client:
        mismatch = provider_client.post(
            "/api/v1/webhooks/pawapay/refunds",
            content=mismatch_body,
            headers=mismatch_headers,
        )
    assert mismatch.json() == {
        "accepted": True,
        "applied": False,
        "state": "NEEDS_REVIEW",
    }

    async def verify_review_state():
        async with api.sessions() as session:
            refund = await session.get(Refund, refund_id)
            return refund.status

    assert asyncio.run(verify_review_state()) == "NEEDS_REVIEW"


def test_admin_can_register_external_refund_without_initiating_it(api):
    async def seed():
        async with api.sessions() as session:
            customer = User(
                id=uuid4(),
                email="refund-owner@example.com",
                password_hash=hash_password("correct horse battery"),
            )
            admin = User(
                id=uuid4(),
                email="refund-admin@example.com",
                password_hash=hash_password("correct horse battery"),
                role="administrator",
            )
            transaction = Transaction(
                customer_id=customer.id,
                provider_deposit_id=uuid4(),
                idempotency_key=uuid4(),
                amount=Decimal("10.00"),
                currency="GHS",
                state="COMPLETED",
            )
            session.add_all([customer, admin, transaction])
            await session.commit()
            return admin.id, transaction.id, transaction.provider_deposit_id

    admin_id, transaction_id, provider_deposit_id = asyncio.run(seed())
    token = create_access_token(admin_id, api.client.app.state.auth_settings)
    idempotency_key = str(uuid4())
    response = api.client.post(
        "/api/v1/admin/refunds",
        json={"transaction_id": str(transaction_id), "amount": "5.00"},
        headers={
            "Authorization": f"Bearer {token}",
            "Idempotency-Key": idempotency_key,
        },
    )
    replay = api.client.post(
        "/api/v1/admin/refunds",
        json={"transaction_id": str(transaction_id), "amount": "5.00"},
        headers={
            "Authorization": f"Bearer {token}",
            "Idempotency-Key": idempotency_key,
        },
    )
    assert response.status_code == replay.status_code == 201
    assert response.json()["status"] == "REGISTERED"
    assert response.json()["provider_refund_id"] == replay.json()["provider_refund_id"]
    assert response.json()["provider_deposit_id"] == str(provider_deposit_id)

    over_limit = api.client.post(
        "/api/v1/admin/refunds",
        json={"transaction_id": str(transaction_id), "amount": "1.00"},
        headers={
            "Authorization": f"Bearer {token}",
            "Idempotency-Key": str(uuid4()),
        },
    )
    assert over_limit.status_code == 409

    rejected = api.client.post(
        f"/api/v1/admin/refunds/{response.json()['provider_refund_id']}/rejections",
        json={"reason": "PawaPay returned REJECTED"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "FAILED"

    released_amount = api.client.post(
        "/api/v1/admin/refunds",
        json={"transaction_id": str(transaction_id), "amount": "6.00"},
        headers={
            "Authorization": f"Bearer {token}",
            "Idempotency-Key": str(uuid4()),
        },
    )
    assert released_amount.status_code == 201
