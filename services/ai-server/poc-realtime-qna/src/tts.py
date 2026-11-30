"""TTS 래퍼 (OpenAI TTS) — 지연시간 계측 포함."""
from __future__ import annotations

import time
from dataclasses import dataclass

from openai import OpenAI

from .config import Config


@dataclass
class TtsResult:
    audio_bytes: bytes
    seconds: float


def synthesize(client: OpenAI, config: Config, text: str, response_format: str = "wav") -> TtsResult:
    t0 = time.perf_counter()
    resp = client.audio.speech.create(
        model=config.tts_model,
        voice=config.tts_voice,
        input=text,
        response_format=response_format,
    )
    elapsed = time.perf_counter() - t0
    audio_bytes = resp.read() if hasattr(resp, "read") else bytes(resp.content)
    return TtsResult(audio_bytes=audio_bytes, seconds=elapsed)
