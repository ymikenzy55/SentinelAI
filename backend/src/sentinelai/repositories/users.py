from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from sentinelai.models import User


async def get_user_by_email(session: AsyncSession, *, email: str) -> User | None:
    return await session.scalar(select(User).where(User.email == email))


async def get_user_by_id(session: AsyncSession, *, user_id: UUID) -> User | None:
    return await session.get(User, user_id)


async def create_customer(
    session: AsyncSession, *, email: str, password_hash: str
) -> User:
    user = User(email=email, password_hash=password_hash, role="customer", active=True)
    session.add(user)
    await session.flush()
    return user
