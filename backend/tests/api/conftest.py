import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from sentinelai.api.main import create_app
from sentinelai.core.config import AuthSettings, PawaPayCallbackSettings
from sentinelai.db.base import Base
from sentinelai.integrations.pawapay.callback_signatures import (
    PawaPayCallbackVerifier,
)
from sentinelai.models import (  # noqa: F401
    AgentRun,
    AuditLog,
    Conversation,
    Dispute,
    Message,
    PaymentEvent,
    RateLimitBucket,
    Refund,
    RefundEvent,
    Transaction,
    User,
    VerificationLog,
)


@dataclass
class ApiTestContext:
    client: TestClient
    sessions: async_sessionmaker[AsyncSession]
    callback_private_key: ec.EllipticCurvePrivateKey

    deposit_callback_url: str = (
        "https://callbacks.example.test/api/v1/webhooks/pawapay/deposits"
    )
    refund_callback_url: str = (
        "https://callbacks.example.test/api/v1/webhooks/pawapay/refunds"
    )


def run(coroutine):
    with asyncio.Runner() as runner:
        return runner.run(coroutine)


@pytest.fixture
def api(tmp_path: Path) -> AsyncIterator[ApiTestContext]:
    database_path = tmp_path / "api-tests.sqlite3"
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{database_path}",
        execution_options={"schema_translate_map": {"sentinelai": None}},
        poolclass=NullPool,
    )

    @event.listens_for(engine.sync_engine, "connect")
    def install_postgresql_compatible_length(connection, _: object) -> None:
        connection.run_async(
            lambda driver_connection: driver_connection.create_function(
                "char_length", 1, len
            )
        )

    async def create_tables():
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

    run(create_tables())
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    callback_private_key = ec.generate_private_key(ec.SECP256R1())
    public_key = (
        callback_private_key.public_key()
        .public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode("ascii")
    )

    async def public_keys_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[{"id": "test-key", "key": public_key}],
        )

    app = create_app(
        auth_settings=AuthSettings(
            auth_secret_key="test-only-secret-key-with-at-least-32-bytes",
        ),
        session_factory=sessions,
        pawapay_callback_settings=PawaPayCallbackSettings(
            pawapay_deposit_callback_url=ApiTestContext.deposit_callback_url,
            pawapay_refund_callback_url=ApiTestContext.refund_callback_url,
        ),
        pawapay_callback_verifier=PawaPayCallbackVerifier(
            transport=httpx.MockTransport(public_keys_handler),
        ),
    )
    try:
        with TestClient(app, client=("127.0.0.1", 1234)) as client:
            yield ApiTestContext(
                client=client,
                sessions=sessions,
                callback_private_key=callback_private_key,
            )
    finally:
        run(engine.dispose())
