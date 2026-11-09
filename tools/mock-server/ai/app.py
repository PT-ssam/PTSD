import asyncio
import io
import json
import logging
import os
import wave
from pathlib import Path
from time import perf_counter

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from faster_whisper import WhisperModel

SAMPLE_RATE = 16_000
FRAME_BYTES = 640
MAX_AUDIO_BYTES = SAMPLE_RATE * 2 * 30
logger = logging.getLogger(__name__)


async def send_event(ws, event_type, data):
    await ws.send_json({"v": 1, "type": event_type, "data": data})


async def reject(ws, error_code, close_code=1008):
    await send_event(ws, "error", {"code": error_code})
    await ws.close(code=close_code)


def read_event(message):
    event = json.loads(message)
    if not isinstance(event, dict) or event.get("v") != 1:
        raise ValueError("지원하지 않는 이벤트")
    return event


def transcribe_pcm(model, pcm):
    # 프레임으로 받은 PCM에 WAV 헤더를 붙여 메모리에서 바로 모델에 전달한다.
    audio = io.BytesIO()
    with wave.open(audio, "wb") as wav:
        wav.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
        wav.writeframes(pcm)
    audio.seek(0)

    started = perf_counter()
    segments, _ = model.transcribe(audio, language="ko", beam_size=1)
    # faster-whisper는 세그먼트를 순회할 때 실제 추론을 수행한다.
    transcript = " ".join(segment.text.strip() for segment in segments).strip()
    return transcript, round((perf_counter() - started) * 1000)


async def serve_session(ws, model):
    await ws.accept()
    try:
        start = read_event(await ws.receive_text())
        session_id = start["data"]["sessionId"]
        if (
            start.get("type") != "session.start"
            or not isinstance(session_id, str)
            or not session_id.isascii()
            or not session_id.isdecimal()
            or session_id[0] == "0"
        ):
            raise ValueError("유효한 session.start가 필요함")

        await send_event(ws, "stream.ready", {
            "sessionId": session_id,
            "encoding": "pcm_s16le",
            "sampleRateHz": SAMPLE_RATE,
            "channels": 1,
        })
        pcm = bytearray()
        while True:
            message = await ws.receive()
            if message["type"] == "websocket.disconnect":
                return
            frame = message.get("bytes")
            if frame is not None:
                if len(frame) != FRAME_BYTES:
                    await reject(ws, "INVALID_AUDIO_FRAME")
                    return
                if len(pcm) + len(frame) > MAX_AUDIO_BYTES:
                    await reject(ws, "AUDIO_TOO_LONG")
                    return
                pcm.extend(frame)
                continue

            kind = read_event(message.get("text")).get("type")
            if kind == "session.abort":
                await ws.close()
                return
            if kind == "answer.finish":
                break
            raise ValueError("지원하지 않는 이벤트")

        if not pcm:
            await reject(ws, "EMPTY_ANSWER")
            return

        try:
            # CPU 추론이 ASGI 이벤트 루프에서 다른 소켓 처리를 막지 않게 한다.
            transcript, stt_ms = await asyncio.to_thread(transcribe_pcm, model, pcm)
        except Exception:
            logger.exception("로컬 STT 처리 실패")
            await reject(ws, "STT_FAILED", close_code=1011)
            return

        await send_event(ws, "answer.finalized", {
            "sessionId": session_id,
            "transcript": transcript,
            "receivedBytes": len(pcm),
            "sttMs": stt_ms,
        })
        # 결과를 받은 FE가 소켓을 닫을 때까지 중계 연결을 유지한다.
        try:
            message = await asyncio.wait_for(ws.receive(), timeout=10)
        except TimeoutError:
            await ws.close()
        else:
            if message["type"] != "websocket.disconnect":
                await ws.close()
    except WebSocketDisconnect:
        return
    except (ValueError, KeyError, TypeError):
        await reject(ws, "INVALID_EVENT")


def create_app(model):
    app = FastAPI()

    @app.get("/health")
    async def health():
        return {"status": "ready"}

    @app.websocket("/internal/ws/sessions")
    async def session(ws: WebSocket):
        await serve_session(ws, model)

    return app


if __name__ == "__main__":
    model_path = os.getenv("STT_MODEL_PATH")
    if not model_path or not (Path(model_path) / "model.bin").is_file():
        raise SystemExit("STT_MODEL_PATH에 CTranslate2 모델 디렉터리를 지정해.")
    model = WhisperModel(model_path, device="cpu", compute_type="int8", local_files_only=True)
    uvicorn.run(
        create_app(model), host="127.0.0.1",
        port=int(os.getenv("MOCK_AI_PORT", "5001")), ws_max_size=16_384,
    )
