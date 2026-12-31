"""Read-only merchant adapter; services must enforce customer authorization."""

import asyncio
from uuid import UUID

import httpx
from pydantic import ValidationError

from sentinelai.core.config import PawaPaySettings
from sentinelai.integrations.pawapay.schemas import (
    DEPOSIT_LOOKUP_ADAPTER,
    DepositFound,
    DepositLookup,
)


class PawaPayError(Exception):
    """Safe error without provider response bodies, request headers, or secrets."""


class PawaPayAuthenticationError(PawaPayError):
    """Missing permission or invalid credentials."""


class PawaPayUnavailableError(PawaPayError):
    """A transport failure or temporary provider failure."""


class PawaPayResponseError(PawaPayError):
    """An unexpected HTTP response or invalid provider payload."""


class PawaPayClient:
    def __init__(
        self,
        settings: PawaPaySettings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._timeout = settings.http_timeout_seconds
        bearer_token = settings.pawapay_api_token.get_secret_value()
        # Only connection failures retry (at most twice). No financial writes exist.
        self._http = httpx.AsyncClient(
            base_url=settings.pawapay_base_url,
            headers={
                "Authorization": f"Bearer {bearer_token}",
                "Accept": "application/json",
            },
            timeout=self._timeout,
            follow_redirects=False,
            trust_env=False,
            transport=transport or httpx.AsyncHTTPTransport(retries=2, trust_env=False),
        )

    async def __aenter__(self) -> "PawaPayClient":
        await self._http.__aenter__()
        return self

    async def __aexit__(self, *args: object) -> None:
        await self._http.aclose()

    async def get_deposit(self, deposit_id: UUID) -> DepositLookup:
        if not isinstance(deposit_id, UUID):
            raise TypeError("deposit_id must be a UUID.")
        try:
            # Bound the whole operation, including retries and streaming body reads.
            async with asyncio.timeout(self._timeout):
                async with self._http.stream(
                    "GET", f"/v2/deposits/{deposit_id}"
                ) as response:
                    if response.status_code in (401, 403):
                        raise PawaPayAuthenticationError(
                            "PawaPay rejected the credentials or permissions."
                        )
                    if response.status_code == 429 or response.status_code >= 500:
                        raise PawaPayUnavailableError(
                            "PawaPay is unavailable or rate-limiting requests."
                        )
                    if response.status_code != 200:
                        raise PawaPayResponseError(
                            f"Unexpected PawaPay HTTP status: {response.status_code}."
                        )
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > 262144:
                            raise PawaPayResponseError("PawaPay response is too large.")
        except (httpx.RequestError, TimeoutError):
            raise PawaPayUnavailableError(
                "PawaPay connection failed or timed out."
            ) from None

        try:
            result = DEPOSIT_LOOKUP_ADAPTER.validate_json(bytes(body))
        except ValidationError:
            raise PawaPayResponseError("Invalid PawaPay deposit response.") from None
        if isinstance(result, DepositFound) and result.data.deposit_id != deposit_id:
            raise PawaPayResponseError(
                "PawaPay returned a different deposit identifier."
            )
        return result
