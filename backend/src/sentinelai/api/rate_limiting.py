"""Rate-limit dependencies for costly or publicly callable API operations."""

import hashlib
import ipaddress
import logging
from typing import Annotated

from fastapi import Depends, HTTPException, Request, WebSocket, status

from sentinelai.api.dependencies import get_auth_settings, get_current_user
from sentinelai.core.config import AuthSettings
from sentinelai.models import User
from sentinelai.repositories.rate_limits import (
    RateLimitStorageUnavailable,
    consume_rate_limit,
)

logger = logging.getLogger(__name__)


async def consume_scoped_rate_limit(
    request: Request | WebSocket,
    *,
    scope: str,
    principal: str,
    limit: int,
) -> bool:
    key = hashlib.sha256(f"{scope}:{principal}".encode()).hexdigest()
    return await consume_rate_limit(
        request.app.state.session_factory,
        key=key,
        limit=limit,
    )


async def _enforce(
    request: Request,
    *,
    scope: str,
    principal: str,
    limit: int,
) -> None:
    try:
        allowed = await consume_scoped_rate_limit(
            request,
            scope=scope,
            principal=principal,
            limit=limit,
        )
    except RateLimitStorageUnavailable:
        logger.exception("Could not persist API rate-limit state.")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Request protection is temporarily unavailable.",
        ) from None
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Try again later.",
            headers={"Retry-After": "60"},
        )


def _client_address(request: Request) -> str:
    if request.client is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Request protection is temporarily unavailable.",
        )
    try:
        return str(ipaddress.ip_address(request.client.host))
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Request protection is temporarily unavailable.",
        ) from None


async def enforce_auth_rate_limit(
    request: Request,
    settings: Annotated[AuthSettings, Depends(get_auth_settings)],
) -> None:
    await _enforce(
        request,
        scope="authentication",
        principal=_client_address(request),
        limit=settings.auth_requests_per_minute,
    )


async def enforce_payment_rate_limit(
    request: Request,
    customer: Annotated[User, Depends(get_current_user)],
    settings: Annotated[AuthSettings, Depends(get_auth_settings)],
) -> None:
    await _enforce(
        request,
        scope="payment",
        principal=str(customer.id),
        limit=settings.payment_requests_per_minute,
    )


async def enforce_support_rate_limit(
    request: Request,
    customer: Annotated[User, Depends(get_current_user)],
    settings: Annotated[AuthSettings, Depends(get_auth_settings)],
) -> None:
    await _enforce(
        request,
        scope="support",
        principal=str(customer.id),
        limit=settings.support_requests_per_minute,
    )
