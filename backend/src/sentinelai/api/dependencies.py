from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, Request, WebSocket, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from sentinelai.core.config import (
    AuthSettings,
    PawaPayCallbackSettings,
    load_pawapay_callback_settings,
    load_pawapay_settings,
)
from sentinelai.core.security import decode_access_token
from sentinelai.integrations.pawapay.client import PawaPayClient
from sentinelai.models import User
from sentinelai.repositories.users import get_user_by_id

_bearer_scheme = HTTPBearer(auto_error=False)


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    factory: async_sessionmaker = request.app.state.session_factory
    async with factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
        else:
            await session.commit()


def get_auth_settings(request: Request) -> AuthSettings:
    return request.app.state.auth_settings


def get_pawapay_callback_settings(request: Request) -> PawaPayCallbackSettings:
    configured = request.app.state.pawapay_callback_settings
    if configured is not None:
        return configured
    try:
        return load_pawapay_callback_settings()
    except ValidationError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Payment callbacks are not configured.",
        ) from None


async def get_current_user(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)
    ],
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[AuthSettings, Depends(get_auth_settings)],
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        user_id: UUID = decode_access_token(credentials.credentials, settings)
    except (jwt.PyJWTError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from None

    user = await get_user_by_id(session, user_id=user_id)
    if user is None or not user.active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


async def require_administrator(
    user: Annotated[User, Depends(get_current_user)],
) -> User:
    if user.role != "administrator":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator access required.",
        )
    return user


@asynccontextmanager
async def pawapay_client_context(
    request: Request | WebSocket,
) -> AsyncIterator[PawaPayClient]:
    configured_client = request.app.state.pawapay_client
    if configured_client is not None:
        yield configured_client
        return

    try:
        settings = load_pawapay_settings()
    except ValidationError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Payment provider is not configured.",
        ) from None

    async with PawaPayClient(settings) as client:
        yield client


async def get_pawapay_client(request: Request) -> AsyncIterator[PawaPayClient]:
    async with pawapay_client_context(request) as client:
        yield client
