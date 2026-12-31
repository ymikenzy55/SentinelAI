import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

from google import genai
from google.genai import types

from sentinelai.core.config import GeminiLiveSettings
from sentinelai.voice.live import GoogleGeminiLiveProvider, LiveToolResult


class FakeSdkSession:
    def __init__(self) -> None:
        self.inputs = []
        self.tool_responses = []

    async def send_realtime_input(self, **kwargs):
        self.inputs.append(kwargs)

    async def send_tool_response(self, **kwargs):
        self.tool_responses.append(kwargs)

    async def receive(self):
        yield SimpleNamespace(
            tool_call=SimpleNamespace(
                function_calls=[
                    SimpleNamespace(
                        id="call-id",
                        name="submit_verified_support_request",
                        args={"message": "Synthetic question."},
                    )
                ]
            ),
            server_content=SimpleNamespace(
                model_turn=SimpleNamespace(
                    parts=[
                        SimpleNamespace(inline_data=SimpleNamespace(data=b"\x00\x01"))
                    ]
                ),
                input_transcription=SimpleNamespace(text="Synthetic question."),
                output_transcription=SimpleNamespace(text="Verified answer."),
                turn_complete=True,
            ),
        )


class FakeAsyncClient:
    def __init__(self, session: FakeSdkSession) -> None:
        self.session = session
        self.closed = False
        self.live = SimpleNamespace(connect=self.connect)
        self.aio = SimpleNamespace(live=self.live, aclose=self.aclose)
        self.model = None
        self.config = None

    @asynccontextmanager
    async def connect(self, *, model, config):
        self.model = model
        self.config = config
        yield self.session

    async def aclose(self):
        self.closed = True


def test_google_live_adapter_uses_sdk_types_and_closes_client(monkeypatch):
    sdk_session = FakeSdkSession()
    sdk_client = FakeAsyncClient(sdk_session)
    client_options = {}

    def fake_client(**kwargs):
        client_options.update(kwargs)
        return sdk_client

    monkeypatch.setattr(genai, "Client", fake_client)
    provider = GoogleGeminiLiveProvider(
        GeminiLiveSettings(gemini_api_key="synthetic-key")
    )

    async def exercise_provider():
        async with provider.connect(config={"response_modalities": ["AUDIO"]}) as live:
            await live.send_text("Synthetic input.")
            await live.send_audio(b"\x01\x00")
            await live.send_audio_end()
            await live.send_tool_response(
                [
                    LiveToolResult(
                        identifier="reply-id",
                        name="submit_verified_support_request",
                        response={"verified_response": "Verified."},
                    )
                ]
            )
            return [event async for event in live.receive()]

    events = asyncio.run(exercise_provider())

    assert client_options["api_key"] == "synthetic-key"
    assert client_options["http_options"] == {"api_version": "v1beta"}
    assert sdk_client.model == "gemini-live-1"
    assert sdk_client.config == {"response_modalities": ["AUDIO"]}
    assert sdk_session.inputs[0] == {"text": "Synthetic input."}
    assert sdk_session.inputs[1]["audio"].data == b"\x01\x00"
    assert sdk_session.inputs[1]["audio"].mime_type == "audio/pcm;rate=16000"
    assert sdk_session.inputs[2] == {"audio_stream_end": True}
    response = sdk_session.tool_responses[0]["function_responses"][0]
    assert isinstance(response, types.FunctionResponse)
    assert response.id == "reply-id"
    assert response.response == {"verified_response": "Verified."}
    assert events[0].audio_chunks == (b"\x00\x01",)
    assert events[0].function_calls[0].arguments == {"message": "Synthetic question."}
    assert events[0].input_transcript == "Synthetic question."
    assert events[0].output_transcript == "Verified answer."
    assert events[0].turn_complete
    assert sdk_client.closed
