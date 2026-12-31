"""Explicit migrations in the application-owned sentinelai schema."""

import asyncio
import os
from pathlib import Path

from alembic import context
from sqlalchemy import text

from sentinelai.core.config import load_database_settings
from sentinelai.db.base import Base
from sentinelai.db.session import create_engine, run_async
from sentinelai.models import PaymentEvent, Transaction, User  # noqa: F401


def migrate(connection):
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        version_table_schema="sentinelai",
        include_schemas=True,
        include_name=lambda name, type_, parent: (
            name == "sentinelai" if type_ == "schema" else True
        ),
    )
    with context.begin_transaction():
        context.run_migrations()


async def online():
    env_file = Path(os.environ.get("SENTINELAI_ENV_FILE", "../.env"))
    engine = create_engine(load_database_settings(env_file))
    try:
        async with asyncio.timeout(60):
            async with engine.begin() as connection:
                await connection.execute(text("CREATE SCHEMA IF NOT EXISTS sentinelai"))
                await connection.run_sync(migrate)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    context.configure(
        url="postgresql+psycopg://",
        target_metadata=Base.metadata,
        literal_binds=True,
        version_table_schema="sentinelai",
    )
    with context.begin_transaction():
        context.execute("CREATE SCHEMA IF NOT EXISTS sentinelai")
        context.run_migrations()
else:
    run_async(online())
