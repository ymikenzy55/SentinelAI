import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
from fastapi.testclient import TestClient

from sentinelai.core.config import AuthSettings
from sentinelai.core.security import create_access_token, hash_password
from sentinelai.models import User


def register(client: TestClient, email: str = "customer@example.com") -> dict:
    response = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "correct horse battery"},
    )
    assert response.status_code == 201
    return response.json()


def test_register_login_and_current_user_persist_without_exposing_hash(api):
    created = register(api.client)
    assert "password_hash" not in created
    assert "password" not in created
    duplicate = api.client.post(
        "/api/v1/auth/register",
        json={"email": "customer@example.com", "password": "another valid password"},
    )
    assert duplicate.status_code == 409

    login = api.client.post(
        "/api/v1/auth/login",
        json={"email": "CUSTOMER@example.com", "password": "correct horse battery"},
    )
    assert login.status_code == 200
    assert login.json()["token_type"] == "bearer"

    current = api.client.get(
        "/api/v1/users/me",
        headers={"Authorization": f"Bearer {login.json()['access_token']}"},
    )
    assert current.status_code == 200
    assert current.json()["id"] == created["id"]
    assert current.json()["role"] == "customer"
    assert api.client.get("/health").json() == {"status": "ok"}


def test_authentication_rejects_bad_password_invalid_signature_and_expired_token(api):
    registered = register(api.client)
    bad_password = api.client.post(
        "/api/v1/auth/login",
        json={"email": "customer@example.com", "password": "wrong password"},
    )
    assert bad_password.status_code == 401
    assert api.client.get("/api/v1/users/me").status_code == 401

    valid = api.client.post(
        "/api/v1/auth/login",
        json={"email": "customer@example.com", "password": "correct horse battery"},
    ).json()["access_token"]
    invalid_signature = valid[:-1] + ("a" if valid[-1] != "a" else "b")
    assert (
        api.client.get(
            "/api/v1/users/me",
            headers={"Authorization": f"Bearer {invalid_signature}"},
        ).status_code
        == 401
    )

    settings = AuthSettings(
        auth_secret_key="test-only-secret-key-with-at-least-32-bytes",
    )
    expired = jwt.encode(
        {
            "sub": registered["id"],
            "iat": datetime.now(UTC) - timedelta(minutes=5),
            "exp": datetime.now(UTC) - timedelta(minutes=1),
            "jti": str(uuid4()),
            "iss": "sentinelai",
        },
        settings.auth_secret_key.get_secret_value(),
        algorithm="HS256",
    )
    response = api.client.get(
        "/api/v1/users/me",
        headers={"Authorization": f"Bearer {expired}"},
    )
    assert response.status_code == 401


def test_roles_come_from_database_and_customer_cannot_read_admin_logs(api):
    async def seed_customer() -> User:
        async with api.sessions() as session:
            user = User(
                id=uuid4(),
                email="role@example.com",
                password_hash=hash_password("correct horse battery"),
                role="customer",
                active=True,
            )
            session.add(user)
            await session.flush()
            await session.commit()
            return user

    customer = asyncio.run(seed_customer())
    settings = AuthSettings(
        auth_secret_key="test-only-secret-key-with-at-least-32-bytes",
    )
    token = create_access_token(customer.id, settings)
    forged_role_token = jwt.decode(
        token,
        settings.auth_secret_key.get_secret_value(),
        algorithms=["HS256"],
        issuer="sentinelai",
    )
    forged_role_token["role"] = "administrator"
    forged = jwt.encode(
        forged_role_token,
        settings.auth_secret_key.get_secret_value(),
        algorithm="HS256",
    )
    response = api.client.get(
        "/api/v1/admin/audit-logs",
        headers={"Authorization": f"Bearer {forged}"},
    )
    assert response.status_code == 403
