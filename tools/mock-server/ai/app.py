import asyncio
import io
import json
import logging
import os
import subprocess
import wave
from pathlib import Path
from time import perf_counter

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from faster_whisper import WhisperModel

SAMPLE_RATE = 16_000
FRAME_BYTES = 640
MAX_AUDIO_BYTES = SAMPLE_RATE * 2 * 30
PARTIAL_STEP_BYTES = SAMPLE_RATE * 2
TTS_FRAME_BYTES = 8192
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


def synthesize_pcm(text):
    result = subprocess.run(
        ["espeak-ng", "-v", "ko", "--stdout", "--stdin"],
        input=text.encode("utf-8"), capture_output=True, check=True, timeout=8,
    )
    with wave.open(io.BytesIO(result.stdout), "rb") as wav:
        if wav.getnchannels() != 1 or wav.getsampwidth() != 2:
            raise ValueError("모노 PCM16 TTS가 필요함")
        return wav.getframerate(), wav.readframes(wav.getnframes())


def matching_words(previous, current):
    for index, (left, right) in enumerate(zip(previous, current)):
        if left.strip(".,!?…") != right.strip(".,!?…"):
            return index
    return min(len(previous), len(current))


async def stream_echo(ws, session_id, pending):
    while (text := await pending.get()) is not None:
        try:
            sample_rate, pcm = await asyncio.to_thread(synthesize_pcm, text)
        except (OSError, subprocess.SubprocessError, ValueError, wave.Error, EOFError):
            logger.exception("TTS 합성 실패")
            await send_event(ws, "tts.error", {"sessionId": session_id, "code": "TTS_FAILED"})
            return
        await send_event(ws, "tts.start", {
            "sessionId": session_id, "encoding": "pcm_s16le", "sampleRateHz": sample_rate,
        })
        for offset in range(0, len(pcm), TTS_FRAME_BYTES):
            await ws.send_bytes(pcm[offset:offset + TTS_FRAME_BYTES])


async def serve_session(ws, model):
    await ws.accept()
    partial_task = None
    echo_task = None
    streaming = True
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
        last_partial_bytes = 0
        echo_queue = asyncio.Queue()
        previous_words = []
        queued_words = 0

        async def publish_partial(snapshot):
            nonlocal previous_words, queued_words
            try:
                transcript, stt_ms = await asyncio.to_thread(transcribe_pcm, model, snapshot)
                if streaming and transcript:
                    await send_event(ws, "answer.partial", {
                        "sessionId": session_id,
                        "transcript": transcript,
                        "receivedBytes": len(snapshot),
                    })
                    if echo_task is not None:
                        words = transcript.split()
                        stable_count = matching_words(previous_words, words)
                        # 연속 두 번 일치한 부분만 읽고, 이미 재생을 예약한 단어는 건너뛴다.
                        if stable_count > queued_words:
                            echo_queue.put_nowait(" ".join(words[queued_words:stable_count]))
                            queued_words = stable_count
                        previous_words = words
                return transcript, stt_ms
            except WebSocketDisconnect:
                return None
            except Exception:
                logger.exception("중간 STT 처리 실패")
                return None

        while True:
            message = await ws.receive()
            if message["type"] == "websocket.disconnect":
                return
            frame = message.get("bytes")
            if frame is not None:
                if len(frame) != FRAME_BYTES:
                    streaming = False
                    await reject(ws, "INVALID_AUDIO_FRAME")
                    return
                if len(pcm) + len(frame) > MAX_AUDIO_BYTES:
                    streaming = False
                    await reject(ws, "AUDIO_TOO_LONG")
                    return
                pcm.extend(frame)
                # 추론 중 도착한 프레임은 계속 쌓고, 다음 추론은 최신 버퍼에서 시작한다.
                if len(pcm) - last_partial_bytes >= PARTIAL_STEP_BYTES and (
                    partial_task is None or partial_task.done()
                ):
                    last_partial_bytes = len(pcm)
                    partial_task = asyncio.create_task(publish_partial(bytes(pcm)))
                continue

            event = read_event(message.get("text"))
            kind = event.get("type")
            if kind == "answer.configure" and not pcm and echo_task is None:
                if event["data"]["mode"] != "echo":
                    raise ValueError("지원하지 않는 음성 모드")
                echo_task = asyncio.create_task(stream_echo(ws, session_id, echo_queue))
                continue
            streaming = False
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
            partial = await partial_task if partial_task is not None else None
            if partial is not None and last_partial_bytes == len(pcm):
                transcript, stt_ms = partial
            else:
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
        if echo_task is not None:
            remaining = " ".join(transcript.split()[queued_words:])
            if remaining:
                echo_queue.put_nowait(remaining)
            echo_queue.put_nowait(None)
            await echo_task
            await send_event(ws, "tts.end", {"sessionId": session_id})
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
        streaming = False
        await reject(ws, "INVALID_EVENT")
    finally:
        for task in (partial_task, echo_task):
            if task is not None:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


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
        create_app(model), host=os.getenv("MOCK_AI_HOST", "127.0.0.1"),
        port=int(os.getenv("MOCK_AI_PORT", "5001")), ws_max_size=16_384,
    )
