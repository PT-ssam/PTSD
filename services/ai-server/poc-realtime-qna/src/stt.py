"""STT 래퍼 (Whisper API) — 지연시간 계측 포함."""
from __future__ import annotations

import io
import time
from dataclasses import dataclass

from openai import OpenAI

from .config import Config


@dataclass
class SttResult:
    text: str
    seconds: float


def transcribe(client: OpenAI, config: Config, audio_bytes: bytes, filename: str = "audio.wav") -> SttResult:
    t0 = time.perf_counter()
    file_obj = io.BytesIO(audio_bytes)
    file_obj.name = filename  # OpenAI SDK가 확장자로 포맷을 추론한다
    resp = client.audio.transcriptions.create(
        model=config.stt_model,
        file=file_obj,
        language="ko",
    )
    elapsed = time.perf_counter() - t0
    text = resp.text if hasattr(resp, "text") else str(resp)
    return SttResult(text=text, seconds=elapsed)
