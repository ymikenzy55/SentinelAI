import asyncio
import wave
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from sentinelai.voice.live import LiveEvent
from sentinelai.voice.prototype import run_prototype


class FakeSession:
    def __init__(self) -> None:
        self.text: str | None = None
        self.audio: list[bytes] = []
        self.audio_ended = False

    async def send_text(self, text: str) -> None:
        self.text = text

    async def send_audio(self, data: bytes) -> None:
        self.audio.append(data)

    async def send_audio_end(self) -> None:
        self.audio_ended = True

    async def send_tool_response(self, results) -> None:
        raise AssertionError("The standalone prototype does not configure tools.")

    async def receive(self):
        yield LiveEvent(audio_chunks=(b"\x00" * 640,), turn_complete=True)


class FakeProvider:
    def __init__(self) -> None:
        self.session = FakeSession()
        self.config = None
        self.closed = False

    @asynccontextmanager
    async def connect(self, *, config):
        self.config = config
        try:
            yield self.session
        finally:
            self.closed = True


def test_text_prototype_saves_synthetic_audio(tmp_path: Path):
    provider = FakeProvider()
    output = tmp_path / "response.wav"

    received = asyncio.run(
        run_prototype(
            provider=provider,
            output_wav=output,
            prompt="Synthetic test prompt.",
        )
    )

    assert provider.session.text == "Synthetic test prompt."
    assert provider.closed
    assert received == 640
    with wave.open(str(output), "rb") as result:
        assert result.getframerate() == 24000
        assert result.getnchannels() == 1
        assert result.readframes(result.getnframes()) == b"\x00" * 640


def test_wav_prototype_streams_pcm_and_ends_the_audio_turn(tmp_path: Path):
    input_wav = tmp_path / "synthetic-input.wav"
    with wave.open(str(input_wav), "wb") as source:
        source.setnchannels(1)
        source.setsampwidth(2)
        source.setframerate(16000)
        source.writeframes(b"\x01\x00" * 320)

    provider = FakeProvider()
    received = asyncio.run(
        run_prototype(
            provider=provider,
            output_wav=tmp_path / "response.wav",
            input_wav=input_wav,
        )
    )

    assert provider.session.audio == [b"\x01\x00" * 320]
    assert provider.session.audio_ended
    assert received == 640


def test_prototype_requires_one_input_source(tmp_path: Path):
    provider = FakeProvider()

    with pytest.raises(ValueError, match="exactly one"):
        asyncio.run(
            run_prototype(
                provider=provider,
                output_wav=tmp_path / "response.wav",
            )
        )


def test_invalid_input_wav_is_rejected_before_provider_connects(tmp_path: Path):
    input_wav = tmp_path / "invalid-input.wav"
    with wave.open(str(input_wav), "wb") as source:
        source.setnchannels(2)
        source.setsampwidth(2)
        source.setframerate(16000)
        source.writeframes(b"\x00" * 640)

    provider = FakeProvider()
    with pytest.raises(ValueError, match="uncompressed mono"):
        asyncio.run(
            run_prototype(
                provider=provider,
                output_wav=tmp_path / "response.wav",
                input_wav=input_wav,
            )
        )

    assert provider.config is None
