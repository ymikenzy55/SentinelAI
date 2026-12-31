from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from sentinelai.api.dependencies import (
    get_auth_settings,
    get_current_user,
    get_session,
)
from sentinelai.api.rate_limiting import enforce_auth_rate_limit
from sentinelai.api.schemas import (
    LoginRequest,
    RegisterRequest,
    TokenResponse,
    UserResponse,
)
from sentinelai.core.config import AuthSettings
from sentinelai.core.security import create_access_token, hash_password, verify_password
from sentinelai.models import User
from sentinelai.repositories.users import create_customer, get_user_by_email

router = APIRouter()


@router.post(
    "/auth/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_auth_rate_limit)],
)
async def register(
    payload: RegisterRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> User:
    email = str(payload.email).strip().lower()
    if await get_user_by_email(session, email=email) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )
    try:
        async with session.begin_nested():
            return await create_customer(
                session, email=email, password_hash=hash_password(payload.password)
            )
    except IntegrityError:
        if await get_user_by_email(session, email=email) is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account with this email already exists.",
            ) from None
        raise


@router.post(
    "/auth/login",
    response_model=TokenResponse,
    dependencies=[Depends(enforce_auth_rate_limit)],
)
async def login(
    payload: LoginRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
    settings: Annotated[AuthSettings, Depends(get_auth_settings)],
) -> TokenResponse:
    email = str(payload.email).strip().lower()
    user = await get_user_by_email(session, email=email)
    if (
        user is None
        or not user.active
        or not verify_password(payload.password, user.password_hash)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return TokenResponse(
        access_token=create_access_token(user.id, settings),
        expires_in=settings.access_token_minutes * 60,
    )


@router.get("/users/me", response_model=UserResponse)
async def read_current_user(
    user: Annotated[User, Depends(get_current_user)],
) -> User:
    return user
