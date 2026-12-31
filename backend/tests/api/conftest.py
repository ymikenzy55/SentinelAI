import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from sentinelai.api.main import create_app
from sentinelai.core.config import AuthSettings
from sentinelai.db.base import Base
from sentinelai.models import (  # noqa: F401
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


@dataclass
class ApiTestContext:
    client: TestClient
    sessions: async_sessionmaker[AsyncSession]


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
    app = create_app(
        auth_settings=AuthSettings(
            auth_secret_key="test-only-secret-key-with-at-least-32-bytes",
        ),
        session_factory=sessions,
    )
    try:
        with TestClient(app) as client:
            yield ApiTestContext(client=client, sessions=sessions)
    finally:
        run(engine.dispose())
