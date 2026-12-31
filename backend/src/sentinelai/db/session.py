"""Engine creation is explicit; imports never connect to PostgreSQL."""

import asyncio
from collections.abc import Coroutine
from typing import Any

from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from sentinelai.core.config import DatabaseSettings


def create_engine(settings: DatabaseSettings) -> AsyncEngine:
    url = make_url(settings.database_url.get_secret_value()).set(
        drivername="postgresql+psycopg"
    )
    return create_async_engine(
        url,
        echo=False,
        hide_parameters=True,
        pool_pre_ping=True,
        pool_size=3,
        max_overflow=2,
        connect_args={"connect_timeout": 10, "prepare_threshold": None},
    )


def session_factory(engine: AsyncEngine) -> async_sessionmaker:
    return async_sessionmaker(engine, expire_on_commit=False)


def run_async[T](coroutine: Coroutine[Any, Any, T]) -> T:
    """Psycopg needs a selector loop on Windows; use the same runner on all OSes."""
    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        return runner.run(coroutine)
