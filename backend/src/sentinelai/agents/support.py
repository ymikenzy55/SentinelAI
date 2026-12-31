import asyncio
import json

import httpx
from pydantic import ValidationError

from sentinelai.agents.schemas import CustomerSupportRequest, CustomerSupportResult
from sentinelai.agents.tools import (
    PaymentInvestigationTools,
    TransactionListInput,
    TransactionToolInput,
)
from sentinelai.core.config import GroqSettings


class GroqAgentError(Exception):
    """Safe Groq error with no credential or provider response data."""


class GroqAuthenticationError(GroqAgentError):
    pass


class GroqUnavailableError(GroqAgentError):
    pass


class GroqResponseError(GroqAgentError):
    pass


class CustomerSupportAgent:
    def __init__(
        self,
        settings: GroqSettings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        api_key = settings.groq_api_key.get_secret_value()
        self._settings = settings
        self._timeout = settings.groq_timeout_seconds
        self._http = httpx.AsyncClient(
            base_url=settings.groq_base_url,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Accept": "application/json",
            },
            timeout=self._timeout,
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )

    async def __aenter__(self) -> "CustomerSupportAgent":
        await self._http.__aenter__()
        return self

    async def __aexit__(self, *args: object) -> None:
        await self._http.aclose()

    async def _completion(self, payload: dict) -> dict:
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

    async def respond(self, request: CustomerSupportRequest) -> CustomerSupportResult:
        if not isinstance(request, CustomerSupportRequest):
            raise TypeError("request must be a CustomerSupportRequest.")

        schema = CustomerSupportResult.model_json_schema()
        payload = {
            "model": self._settings.groq_model,
            "temperature": 0,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are SentinelAI's financial customer support agent. "
                        "Use only supplied evidence. Never invent transactions, "
                        "statuses, amounts, refunds, or payment outcomes. "
                        "Do not claim success unless the evidence supports it."
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        request.model_dump(mode="json"),
                        separators=(",", ":"),
                    ),
                },
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "customer_support_result",
                    "strict": True,
                    "schema": schema,
                },
            },
        }
        envelope = await self._completion(payload)
        try:
            content = envelope["choices"][0]["message"]["content"]
            return CustomerSupportResult.model_validate_json(content)
        except (json.JSONDecodeError, KeyError, IndexError, TypeError, ValidationError):
            raise GroqResponseError("Invalid Groq agent response.") from None

    async def respond_with_tools(
        self,
        request: CustomerSupportRequest,
        tools: PaymentInvestigationTools,
    ) -> CustomerSupportResult:
        if not isinstance(request, CustomerSupportRequest):
            raise TypeError("request must be a CustomerSupportRequest.")
        if not isinstance(tools, PaymentInvestigationTools):
            raise TypeError("tools must be PaymentInvestigationTools.")

        system_content = (
            "You are SentinelAI's financial customer support agent. "
            "Use only purpose-built tools and supplied evidence. Never invent "
            "transactions, statuses, amounts, refunds, or payment outcomes."
        )
        messages = [
            {"role": "system", "content": system_content},
            {
                "role": "user",
                "content": json.dumps(
                    request.model_dump(mode="json"),
                    separators=(",", ":"),
                ),
            },
        ]
        tool_definitions = [
            {
                "type": "function",
                "function": {
                    "name": "get_customer_transactions",
                    "description": (
                        "List transactions owned by the authenticated customer."
                    ),
                    "parameters": TransactionListInput.model_json_schema(),
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "get_transaction_details",
                    "description": (
                        "Get one transaction owned by the authenticated customer."
                    ),
                    "parameters": TransactionToolInput.model_json_schema(),
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "verify_payment_status",
                    "description": "Poll PawaPay for one authorized transaction.",
                    "parameters": TransactionToolInput.model_json_schema(),
                },
            },
        ]

        for _ in range(3):
            envelope = await self._completion(
                {
                    "model": self._settings.groq_model,
                    "temperature": 0,
                    "messages": messages,
                    "tools": tool_definitions,
                    "tool_choice": "auto",
                }
            )
            try:
                message = envelope["choices"][0]["message"]
            except (KeyError, IndexError, TypeError):
                raise GroqResponseError(
                    "Invalid Groq tool-response envelope."
                ) from None
            tool_calls = message.get("tool_calls")
            if not tool_calls:
                break
            messages.append(message)
            for tool_call in tool_calls:
                try:
                    name = tool_call["function"]["name"]
                    arguments = json.loads(tool_call["function"]["arguments"])
                except (KeyError, json.JSONDecodeError, TypeError):
                    raise GroqResponseError("Invalid Groq tool call.") from None

                if name == "get_customer_transactions":
                    result = await tools.get_customer_transactions(
                        TransactionListInput.model_validate(arguments)
                    )
                elif name == "get_transaction_details":
                    result = await tools.get_transaction_details(
                        TransactionToolInput.model_validate(arguments)
                    )
                elif name == "verify_payment_status":
                    result = await tools.verify_payment_status(
                        TransactionToolInput.model_validate(arguments)
                    )
                else:
                    raise GroqResponseError("Groq requested an unknown tool.")

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tool_call["id"],
                        "content": json.dumps(
                            result.model_dump(mode="json"),
                            separators=(",", ":"),
                        ),
                    }
                )
        else:
            raise GroqResponseError("Groq exceeded the allowed tool-call count.")

        schema = CustomerSupportResult.model_json_schema()
        final = await self._completion(
            {
                "model": self._settings.groq_model,
                "temperature": 0,
                "messages": messages,
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "customer_support_result",
                        "strict": True,
                        "schema": schema,
                    },
                },
            }
        )
        try:
            content = final["choices"][0]["message"]["content"]
            return CustomerSupportResult.model_validate_json(content)
        except (json.JSONDecodeError, KeyError, IndexError, TypeError, ValidationError):
            raise GroqResponseError("Invalid Groq agent response.") from None
