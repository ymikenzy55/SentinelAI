import asyncio
import base64
from contextlib import asynccontextmanager
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import WebSocketDisconnect

import sentinelai.api.v1.voice as voice_routes
from sentinelai.core.config import AuthSettings, GeminiLiveSettings
from sentinelai.core.security import create_access_token, hash_password
from sentinelai.models import Conversation, User
from sentinelai.voice.live import LiveEvent, LiveToolCall

AUTH_SETTINGS = AuthSettings(
    auth_secret_key="test-only-secret-key-with-at-least-32-bytes",
)


class FakeLiveSession:
    def __init__(self, *, transcript="Your payment is processing.") -> None:
        self.transcript = transcript
        self.incoming_audio: list[bytes] = []
        self.text_inputs: list[str] = []
        self.audio_ended = False
        self.responses = []
        self._events: asyncio.Queue[LiveEvent] = asyncio.Queue()

    async def send_text(self, text: str) -> None:
        self.text_inputs.append(text)
        await self._events.put(
            LiveEvent(
                function_calls=(
                    LiveToolCall(
                        identifier="synthetic-call",
                        name="submit_verified_support_request",
                        arguments={"message": text},
                    ),
                )
            )
        )

    async def send_audio(self, data: bytes) -> None:
        self.incoming_audio.append(data)

    async def send_audio_end(self) -> None:
        self.audio_ended = True
        await self._events.put(
            LiveEvent(
                function_calls=(
                    LiveToolCall(
                        identifier="synthetic-audio-call",
                        name="submit_verified_support_request",
                        arguments={"message": "Synthetic audio support request."},
                    ),
                )
            )
        )

    async def send_tool_response(self, results) -> None:
        self.responses.extend(results)
        await self._events.put(
            LiveEvent(
                output_transcript=self.transcript,
                audio_chunks=(b"\x00\x01",),
                turn_complete=True,
            )
        )

    async def receive(self):
        while True:
            yield await self._events.get()


class FakeLiveProvider:
    def __init__(self, *, transcript="Your payment is processing.") -> None:
        self.session = FakeLiveSession(transcript=transcript)
        self.config = None
        self.closed = False

    @asynccontextmanager
    async def connect(self, *, config):
        self.config = config
        try:
            yield self.session
        finally:
            self.closed = True


def _seed_voice_conversations(api):
    async def seed():
        async with api.sessions() as session:
            owner = User(
                id=uuid4(),
                email="voice-owner@example.com",
                password_hash=hash_password("correct horse battery"),
            )
            other = User(
                id=uuid4(),
                email="voice-other@example.com",
                password_hash=hash_password("correct horse battery"),
            )
            conversation = Conversation(
                id=uuid4(),
                customer_id=owner.id,
                state="ACTIVE",
            )
            session.add_all([owner, other, conversation])
            await session.commit()
            return owner.id, other.id, conversation.id

    return asyncio.run(seed())


def _configure_voice(api, provider):
    api.client.app.state.gemini_live_settings = GeminiLiveSettings(
        gemini_api_key="synthetic-test-api-key"
    )
    api.client.app.state.gemini_live_provider = provider


def test_voice_websocket_rejects_missing_authentication(api):
    _, _, conversation_id = _seed_voice_conversations(api)

    with pytest.raises(WebSocketDisconnect) as error:
        with api.client.websocket_connect(
            f"/api/v1/conversations/{conversation_id}/voice"
        ):
            pass

    assert error.value.code == 4401


def test_voice_websocket_cannot_open_another_customers_conversation(api):
    _, other_id, conversation_id = _seed_voice_conversations(api)
    provider = FakeLiveProvider()
    _configure_voice(api, provider)
    headers = {
        "Authorization": f"Bearer {create_access_token(other_id, AUTH_SETTINGS)}"
    }

    with pytest.raises(WebSocketDisconnect) as error:
        with api.client.websocket_connect(
            f"/api/v1/conversations/{conversation_id}/voice",
            headers=headers,
        ):
            pass

    assert error.value.code == 4404
    assert provider.config is None


def test_voice_websocket_closes_when_the_token_is_no_longer_valid(api, monkeypatch):
    owner_id, _, conversation_id = _seed_voice_conversations(api)
    provider = FakeLiveProvider()
    _configure_voice(api, provider)
    headers = {
        "Authorization": f"Bearer {create_access_token(owner_id, AUTH_SETTINGS)}"
    }

    async def invalid_token(*_args, **_kwargs):
        return False

    monkeypatch.setattr(voice_routes, "_token_is_active", invalid_token)

    with pytest.raises(WebSocketDisconnect) as error:
        with api.client.websocket_connect(
            f"/api/v1/conversations/{conversation_id}/voice",
            headers=headers,
        ) as websocket:
            websocket.receive_json()

    assert error.value.code == 4401
    assert provider.closed


@pytest.mark.parametrize(
    ("transcript", "expected_audio_type"),
    [
        ("Your payment is processing.", "audio"),
        ("An unverified different answer.", "audio_unavailable"),
    ],
)
def test_voice_tool_uses_owned_verified_support_and_filters_audio(
    api, monkeypatch, transcript, expected_audio_type
):
    owner_id, _, conversation_id = _seed_voice_conversations(api)
    provider = FakeLiveProvider(transcript=transcript)
    _configure_voice(api, provider)
    api.client.app.state.pawapay_client = object()
    token = create_access_token(owner_id, AUTH_SETTINGS)
    headers = {"Authorization": f"Bearer {token}"}
    calls = []

    async def fake_support_message(
        _session, *, customer_id, conversation_id, content, pawapay
    ):
        calls.append((customer_id, conversation_id, content, pawapay))
        return SimpleNamespace(content="Your payment is processing.")

    monkeypatch.setattr(
        voice_routes,
        "process_support_message",
        fake_support_message,
    )

    with api.client.websocket_connect(
        f"/api/v1/conversations/{conversation_id}/voice",
        headers=headers,
    ) as websocket:
        websocket.send_json({"type": "text", "text": "What is my payment status?"})
        assistant_text = websocket.receive_json()
        audio_result = websocket.receive_json()

    assert assistant_text == {
        "type": "assistant_text",
        "text": "Your payment is processing.",
    }
    assert audio_result["type"] == expected_audio_type
    if expected_audio_type == "audio":
        assert base64.b64decode(audio_result["data"]) == b"\x00\x01"
    assert calls == [
        (
            owner_id,
            conversation_id,
            "What is my payment status?",
            api.client.app.state.pawapay_client,
        )
    ]
    assert provider.session.responses[0].response == {
        "verified_response": "Your payment is processing."
    }
    assert provider.config["tools"][0]["function_declarations"][0]["behavior"] == (
        "BLOCKING"
    )
    assert "synthetic-test-api-key" not in repr(provider.config)
    assert "Bearer" not in repr(provider.config)
    assert provider.closed


def test_voice_websocket_streams_audio_frames_and_closes_the_audio_turn(
    api, monkeypatch
):
    owner_id, _, conversation_id = _seed_voice_conversations(api)
    provider = FakeLiveProvider()
    _configure_voice(api, provider)
    api.client.app.state.pawapay_client = object()
    headers = {
        "Authorization": f"Bearer {create_access_token(owner_id, AUTH_SETTINGS)}"
    }

    async def fake_support_message(
        _session, *, customer_id, conversation_id, content, pawapay
    ):
        return SimpleNamespace(content="Your payment is processing.")

    monkeypatch.setattr(
        voice_routes,
        "process_support_message",
        fake_support_message,
    )

    with api.client.websocket_connect(
        f"/api/v1/conversations/{conversation_id}/voice",
        headers=headers,
    ) as websocket:
        websocket.send_bytes(b"\x00\x00")
        websocket.send_json({"type": "audio_end"})
        websocket.receive_json()
        websocket.receive_json()

    assert provider.session.incoming_audio == [b"\x00\x00"]
    assert provider.session.audio_ended


def test_voice_websocket_rejects_malformed_pcm_frame(api):
    owner_id, _, conversation_id = _seed_voice_conversations(api)
    provider = FakeLiveProvider()
    _configure_voice(api, provider)
    headers = {
        "Authorization": f"Bearer {create_access_token(owner_id, AUTH_SETTINGS)}"
    }

    with pytest.raises(WebSocketDisconnect) as error:
        with api.client.websocket_connect(
            f"/api/v1/conversations/{conversation_id}/voice",
            headers=headers,
        ) as websocket:
            websocket.send_bytes(b"\x00")
            websocket.receive_json()

    assert error.value.code == 4400
