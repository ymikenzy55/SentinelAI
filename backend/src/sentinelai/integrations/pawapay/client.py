"""Merchant adapter; services must enforce customer authorization."""

import asyncio
import json
from decimal import Decimal
from uuid import UUID

import httpx
from pydantic import ValidationError

from sentinelai.core.config import PawaPaySettings
from sentinelai.domain.transaction_rules import validate_amount
from sentinelai.integrations.pawapay.schemas import (
    DEPOSIT_INITIATION_ADAPTER,
    DEPOSIT_LOOKUP_ADAPTER,
    DepositFound,
    DepositInitiation,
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

    async def initiate_deposit(
        self,
        *,
        deposit_id: UUID,
        amount: Decimal,
        currency: str,
        provider: str,
        phone_number: str,
    ) -> DepositInitiation:
        if not isinstance(deposit_id, UUID):
            raise TypeError("deposit_id must be a UUID.")
        amount = validate_amount(amount, currency)
        if (
            not isinstance(provider, str)
            or not provider
            or provider != provider.strip()
        ):
            raise ValueError("provider must be a nonempty canonical string.")
        if not provider.isascii() or not provider.replace("_", "").isalnum():
            raise ValueError(
                "provider must contain only ASCII letters, digits or underscores."
            )
        if provider != provider.upper():
            raise ValueError("provider must be canonical uppercase.")
        if not isinstance(phone_number, str) or not phone_number.isascii():
            raise ValueError("phone_number must contain only ASCII characters.")
        if not phone_number.isdigit() or not 8 <= len(phone_number) <= 15:
            raise ValueError("phone_number must be an international MSISDN.")

        payload = json.dumps(
            {
                "depositId": str(deposit_id),
                "amount": format(amount.quantize(Decimal("0.01")), "f"),
                "currency": currency,
                "payer": {
                    "type": "MMO",
                    "accountDetails": {
                        "provider": provider,
                        "phoneNumber": phone_number,
                    },
                },
            },
            separators=(",", ":"),
        ).encode("utf-8")

        try:
            async with asyncio.timeout(self._timeout):
                async with self._http.stream(
                    "POST",
                    "/v2/deposits",
                    content=payload,
                    headers={"Content-Type": "application/json"},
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
            result = DEPOSIT_INITIATION_ADAPTER.validate_json(bytes(body))
        except ValidationError:
            raise PawaPayResponseError("Invalid PawaPay initiation response.") from None
        if result.deposit_id != deposit_id:
            raise PawaPayResponseError(
                "PawaPay returned a different deposit identifier."
            )
        return result
