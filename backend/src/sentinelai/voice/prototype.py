import argparse
import asyncio
import wave
from collections.abc import Iterator
from pathlib import Path

from sentinelai.core.config import load_gemini_live_settings
from sentinelai.voice.live import (
    GeminiLiveProvider,
    GoogleGeminiLiveProvider,
    live_config,
)

_SYNTHETIC_PROMPT = "This is a synthetic voice-interface test. Please reply briefly."
_INPUT_SAMPLE_RATE = 16000
_OUTPUT_SAMPLE_RATE = 24000
_FRAME_SAMPLES = 320


def _read_pcm_frames(path: Path) -> Iterator[bytes]:
    with wave.open(str(path), "rb") as source:
        while frame := source.readframes(_FRAME_SAMPLES):
            yield frame


def _validate_input_wav(path: Path, *, max_duration_seconds: int) -> None:
    with wave.open(str(path), "rb") as source:
        if (
            source.getnchannels() != 1
            or source.getsampwidth() != 2
            or source.getframerate() != _INPUT_SAMPLE_RATE
            or source.getcomptype() != "NONE"
        ):
            raise ValueError(
                "Input WAV must be uncompressed mono 16-bit PCM at 16 kHz."
            )
        if source.getnframes() == 0:
            raise ValueError("Input WAV contains no audio frames.")
        if source.getnframes() > max_duration_seconds * _INPUT_SAMPLE_RATE:
            raise ValueError("Input WAV exceeds the maximum prototype session length.")


async def run_prototype(
    *,
    provider: GeminiLiveProvider,
    output_wav: Path,
    prompt: str | None = None,
    input_wav: Path | None = None,
    max_session_seconds: int = 300,
) -> int:
    if (prompt is None) == (input_wav is None):
        raise ValueError("Provide exactly one of prompt or input_wav.")
    if prompt is not None and not prompt.strip():
        raise ValueError("Prompt must not be empty.")
    if not 30 <= max_session_seconds <= 600:
        raise ValueError("Session length must be between 30 and 600 seconds.")
    if input_wav is not None:
        _validate_input_wav(input_wav, max_duration_seconds=max_session_seconds)

    config = live_config(
        system_instruction=(
            "This is a prototype using synthetic test data only. Do not ask for or "
            "process financial credentials or real customer information. Reply "
            "briefly in spoken audio."
        )
    )
    received_audio = bytearray()
    async with asyncio.timeout(max_session_seconds):
        async with provider.connect(config=config) as session:
            if prompt is not None:
                await session.send_text(prompt)
            else:
                if input_wav is None:
                    raise ValueError("Provide exactly one of prompt or input_wav.")
                for frame in _read_pcm_frames(input_wav):
                    await session.send_audio(frame)
                    await asyncio.sleep(len(frame) / (_INPUT_SAMPLE_RATE * 2))
                await session.send_audio_end()

            async for event in session.receive():
                for chunk in event.audio_chunks:
                    received_audio.extend(chunk)
                if event.turn_complete:
                    break

    if not received_audio:
        raise RuntimeError("Gemini Live returned no audio for the prototype turn.")
    output_wav.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(output_wav), "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(_OUTPUT_SAMPLE_RATE)
        target.writeframes(received_audio)
    return len(received_audio)


async def _main(args: argparse.Namespace) -> None:
    settings = load_gemini_live_settings()
    provider = GoogleGeminiLiveProvider(settings)
    received_bytes = await run_prototype(
        provider=provider,
        output_wav=args.output_wav,
        prompt=args.text if args.input_wav is None else None,
        input_wav=args.input_wav,
        max_session_seconds=settings.gemini_live_max_session_seconds,
    )
    print(
        f"Saved {received_bytes} bytes of synthetic-response audio to {args.output_wav}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Opt-in Gemini Live prototype; use synthetic data only."
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--text", default=_SYNTHETIC_PROMPT)
    source.add_argument("--input-wav", type=Path)
    parser.add_argument(
        "--output-wav",
        type=Path,
        default=Path("gemini-live-response.wav"),
    )
    asyncio.run(_main(parser.parse_args()))


if __name__ == "__main__":
    main()
