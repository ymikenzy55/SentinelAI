import asyncio
import json

import httpx

from sentinelai.core.config import GroqSettings


class GroqAgentError(Exception):
    """Safe Groq error with no credential or provider response data."""


class GroqAuthenticationError(GroqAgentError):
    """Groq rejected the configured credentials."""


class GroqUnavailableError(GroqAgentError):
    """Groq could not complete a request before the configured deadline."""


class GroqResponseError(GroqAgentError):
    """Groq returned an unexpected response."""


class GroqChatClient:
    def __init__(
        self,
        settings: GroqSettings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._timeout = settings.groq_timeout_seconds
        self._http = httpx.AsyncClient(
            base_url=settings.groq_base_url,
            headers={
                "Authorization": (f"Bearer {settings.groq_api_key.get_secret_value()}"),
                "Accept": "application/json",
            },
            timeout=self._timeout,
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )

    async def __aenter__(self) -> "GroqChatClient":
        await self._http.__aenter__()
        return self

    async def __aexit__(self, *args: object) -> None:
        await self._http.aclose()

    async def complete(self, payload: dict) -> dict:
        try:
            async with asyncio.timeout(self._timeout):
                async with self._http.stream(
                    "POST",
                    "/chat/completions",
                    json=payload,
                ) as response:
                    if response.status_code in (401, 403):
                        raise GroqAuthenticationError(
                            "Groq rejected the credentials or permissions."
                        )
                    if response.status_code == 429 or response.status_code >= 500:
                        raise GroqUnavailableError(
                            "Groq is unavailable or rate-limiting requests."
                        )
                    if response.status_code != 200:
                        raise GroqResponseError(
                            f"Unexpected Groq HTTP status: {response.status_code}."
                        )
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > 262144:
                            raise GroqResponseError("Groq response is too large.")
        except (httpx.RequestError, TimeoutError):
            raise GroqUnavailableError("Groq connection failed or timed out.") from None
        try:
            return json.loads(body)
        except json.JSONDecodeError:
            raise GroqResponseError("Invalid Groq agent response.") from None
