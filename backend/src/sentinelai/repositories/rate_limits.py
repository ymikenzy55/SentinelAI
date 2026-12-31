"""Database-atomic request throttling shared by all API workers."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import case
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker

from sentinelai.models import RateLimitBucket


class RateLimitStorageUnavailable(Exception):
    """Rate-limit state could not be persisted."""


async def consume_rate_limit(
    sessions: async_sessionmaker,
    *,
    key: str,
    limit: int,
    window_seconds: int = 60,
    now: datetime | None = None,
) -> bool:
    current_time = now or datetime.now(UTC)
    cutoff = current_time - timedelta(seconds=window_seconds)
    try:
        async with sessions() as session:
            dialect = session.get_bind().dialect.name
            if dialect == "postgresql":
                insert = postgresql_insert
            elif dialect == "sqlite":
                insert = sqlite_insert
            else:
                raise RateLimitStorageUnavailable

            statement = insert(RateLimitBucket).values(
                bucket_key=key,
                window_started_at=current_time,
                request_count=1,
            )
            expired = RateLimitBucket.window_started_at <= cutoff
            statement = statement.on_conflict_do_update(
                index_elements=[RateLimitBucket.bucket_key],
                set_={
                    "window_started_at": case(
                        (expired, current_time),
                        else_=RateLimitBucket.window_started_at,
                    ),
                    "request_count": case(
                        (expired, 1),
                        else_=RateLimitBucket.request_count + 1,
                    ),
                },
            ).returning(RateLimitBucket.request_count)
            count = await session.scalar(statement)
            await session.commit()
    except SQLAlchemyError as error:
        raise RateLimitStorageUnavailable from error
    return count <= limit
