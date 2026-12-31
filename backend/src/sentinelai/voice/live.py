import base64
from collections.abc import AsyncIterator, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from typing import Protocol

from google.genai.errors import APIError
from google.genai.live import AsyncSession
from websockets.exceptions import WebSocketException

from sentinelai.core.config import GeminiLiveSettings


class GeminiLiveConnectionError(Exception):
    """Gemini Live could not maintain the requested session."""


@dataclass(frozen=True)
class LiveToolCall:
    identifier: str | None
    name: str
    arguments: Mapping[str, object]


@dataclass(frozen=True)
class LiveToolResult:
    identifier: str | None
    name: str
    response: Mapping[str, object]


@dataclass(frozen=True)
class LiveEvent:
    function_calls: tuple[LiveToolCall, ...] = ()
    audio_chunks: tuple[bytes, ...] = ()
    input_transcript: str | None = None
    output_transcript: str | None = None
    turn_complete: bool = False


class GeminiLiveSession(Protocol):
    async def send_text(self, text: str) -> None: ...

    async def send_audio(self, data: bytes) -> None: ...

    async def send_audio_end(self) -> None: ...

    async def send_tool_response(self, results: list[LiveToolResult]) -> None: ...

    def receive(self) -> AsyncIterator[LiveEvent]: ...


class GeminiLiveProvider(Protocol):
    def connect(
        self, *, config: Mapping[str, object]
    ) -> AbstractAsyncContextManager[GeminiLiveSession]: ...


class _GoogleGeminiLiveSession:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def send_text(self, text: str) -> None:
        await self._session.send_realtime_input(text=text)

    async def send_audio(self, data: bytes) -> None:
        from google.genai import types

        await self._session.send_realtime_input(
            audio=types.Blob(data=data, mime_type="audio/pcm;rate=16000")
        )

    async def send_audio_end(self) -> None:
        await self._session.send_realtime_input(audio_stream_end=True)

    async def send_tool_response(self, results: list[LiveToolResult]) -> None:
        from google.genai import types

        await self._session.send_tool_response(
            function_responses=[
                types.FunctionResponse(
                    id=result.identifier,
                    name=result.name,
                    response=dict(result.response),
                )
                for result in results
            ]
        )

    async def receive(self) -> AsyncIterator[LiveEvent]:
        async for message in self._session.receive():
            content = message.server_content
            parts = (
                content.model_turn.parts
                if content is not None
                and content.model_turn is not None
                and content.model_turn.parts is not None
                else ()
            )
            audio_chunks = []
            for part in parts:
                inline_data = part.inline_data
                if inline_data is None or inline_data.data is None:
                    continue
                data = inline_data.data
                audio_chunks.append(
                    base64.b64decode(data, validate=True)
                    if isinstance(data, str)
                    else bytes(data)
                )

            function_calls = ()
            if message.tool_call is not None:
                function_calls = tuple(
                    LiveToolCall(
                        identifier=call.id,
                        name=call.name,
                        arguments=(call.args if isinstance(call.args, dict) else {}),
                    )
                    for call in message.tool_call.function_calls or ()
                )

            yield LiveEvent(
                function_calls=function_calls,
                audio_chunks=tuple(audio_chunks),
                input_transcript=(
                    content.input_transcription.text
                    if content is not None and content.input_transcription is not None
                    else None
                ),
                output_transcript=(
                    content.output_transcription.text
                    if content is not None and content.output_transcription is not None
                    else None
                ),
                turn_complete=bool(content and content.turn_complete),
            )


class GoogleGeminiLiveProvider:
    def __init__(self, settings: GeminiLiveSettings) -> None:
        self._settings = settings

    @asynccontextmanager
    async def connect(
        self, *, config: Mapping[str, object]
    ) -> AsyncIterator[GeminiLiveSession]:
        from google import genai

        client = genai.Client(
            api_key=self._settings.gemini_api_key.get_secret_value(),
            http_options={"api_version": "v1beta"},
        )
        try:
            async with client.aio.live.connect(
                model=self._settings.gemini_live_model,
                config=dict(config),
            ) as session:
                yield _GoogleGeminiLiveSession(session)
        except (APIError, WebSocketException, OSError, TimeoutError) as error:
            raise GeminiLiveConnectionError(
                "Gemini Live session could not be completed."
            ) from error
        finally:
            await client.aio.aclose()


def live_config(
    *, system_instruction: str, tools: list[dict[str, object]] | None = None
) -> dict[str, object]:
    config: dict[str, object] = {
        "response_modalities": ["AUDIO"],
        "input_audio_transcription": {},
        "output_audio_transcription": {},
        "system_instruction": system_instruction,
    }
    if tools is not None:
        config["tools"] = tools
    return config
