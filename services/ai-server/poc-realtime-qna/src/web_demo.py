"""간단한 웹 UI로 TTS(질문)->STT(답변)->RAG(꼬리질문)->TTS 루프를 브라우저에서 체험.

터미널 기반 live_demo.py와 달리 실제 화면(브라우저)에서 질문이 끝나면 마이크가 자동으로
켜지고, 답변이 끝나면 버튼 한 번으로 종료해서 바로 다음 질문을 받을 수 있다.

파이프라인 모드는 턴마다 바꿀 수 있다 (`mode` 폼 필드: "a" | "b" | "compare"):
  - "a": Pipeline A(캐스케이드)만 실행, 그 결과로 대화를 이어간다.
  - "b": Pipeline B(Realtime, 사전주입)만 실행, 그 결과로 대화를 이어간다.
  - "compare": 같은 답변 음성을 A/B 둘 다에 흘려서 한 턴 안에서 나란히 비교하고,
    대화는 A 결과로 이어간다(공식 흐름은 A, B는 그 턴의 비교 참고용).
Pipeline B-tool(함수호출)은 세션을 브라우저와 계속 유지해야 해서 이 PoC 범위 밖이다.

Pipeline B는 RAG 검색에 쓸 "답변 텍스트"가 세션 시작 전에 필요하다(사전주입 구조의
근본적 제약). 실제 서비스라면 이것도 STT가 필요하다는 뜻이라, 여기서는 Pipeline A가
이미 돌린 Whisper 결과를 그대로 재사용해서 중복 STT 호출 없이 B의 retrieval_query로
쓴다.

브라우저 MediaRecorder가 만드는 포맷(webm/opus 등)을 Whisper는 바로 받아들이지만,
Realtime API(Pipeline B)는 PCM16/24kHz raw 오디오가 필요하므로 ffmpeg로 변환한다.

사용법:
    uv run uvicorn src.web_demo:app --port 8000
    브라우저에서 http://localhost:8000 접속
"""
from __future__ import annotations

import base64
import dataclasses
import asyncio
import hashlib
import gc
import importlib.util
import inspect
import io
import json
import logging
import os
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import unicodedata
from collections import OrderedDict
from collections.abc import Sequence
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, Form, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from openai import OpenAI

from .benchmark import parse_expected_qna
from .personas import JURORS
from .pipeline_cascaded import speak_question
from .pipeline_realtime import run_realtime_turn
from .rag_followup import generate_followup
from .rag_index import build_index, chunks_from_pdf
from .stt import transcribe
from .config import load_config
from .ai_eval.lab_backend import router as lab_router
from .ai_eval.lab_reports import router as lab_reports_router
from .ai_eval.lab_auth import router as lab_auth_router, auth_middleware
from .ai_eval.lab_admin import router as lab_admin_router
from .ai_eval.flow_trace import FlowTraceMiddleware
from .ai_eval import proposals as proposals_module
from .ai_eval.rounds import router as rounds_router
from .ai_eval.practice_quiz import router as practice_router
from .ai_eval.round_reports import router as round_reports_router
from .ai_eval.round_aggregates import router as round_aggregates_router
from .ai_eval.schedules import router as schedules_router
from .ai_eval.judge_panels import router as judge_panels_router
from .ai_eval.judge_presets import router as judge_presets_router
from .ai_eval.account import router as account_router
from .ai_eval.question_feedback import router as question_feedback_router
from .ai_eval.be_jobs import router as be_jobs_router
from .ai_eval.be_initial_drafts import router as be_initial_drafts_router
from .ai_eval.session_audio import router as session_audio_router
from .ai_eval.evaluation_jobs import router as evaluation_jobs_router

app = FastAPI(title="PT쌤 실시간 QnA 웹 데모 (Pipeline A vs B 비교)")
app.middleware('http')(auth_middleware)
app.add_middleware(FlowTraceMiddleware)
app.include_router(lab_router)
app.include_router(session_audio_router)   # /internal/ws/sessions (J-03 오디오 계층, BE 결합 시험)
app.include_router(lab_reports_router)
app.include_router(lab_auth_router)
app.include_router(lab_admin_router)
app.include_router(proposals_module.router)
app.include_router(proposals_module.admin_router)    # 11.18 시안: 관리자 삭제된 제안(되돌리기 · 완전 삭제)
app.include_router(rounds_router)
app.include_router(practice_router)
app.include_router(round_reports_router)
app.include_router(round_aggregates_router)   # 11.16 시안: 누적 보고서
app.include_router(schedules_router)          # 일정
app.include_router(judge_panels_router)       # 심사위원 구성
app.include_router(judge_presets_router)      # 구성 저장 · 불러오기(내 구성 · 공유 구성, 11.24 시안)
app.include_router(account_router)            # 계정 정보
app.include_router(question_feedback_router)  # v5 시안: 질문 평가 · 북마크
app.include_router(be_jobs_router)            # BE 연동: /internal/persona-generation-jobs, /internal/document-jobs (P-05)
app.include_router(evaluation_jobs_router)    # BE 연동: /internal/evaluation-jobs (P-07, 조직 BE에는 아직 없음)
app.include_router(be_initial_drafts_router)  # BE 연동: /internal/initial-persona-draft-jobs (조직 develop PR #39)


@app.on_event("startup")
def _recover_interrupted_analyses() -> None:
    # Analyses run in-process threads; a restart kills them, so mark them FAILED (retryable).
    proposals_module.recover_interrupted_analyses()
    from .ai_eval.rounds import recover_interrupted_rounds
    recover_interrupted_rounds()  # 재시작으로 끊긴 회차 판정·보고서 작업을 다시 돌린다
    from .ai_eval import jobs
    jobs.start_embedded_worker()  # PTSSAM_ROLE=all + PTSSAM_JOB_QUEUE=db|redis 일 때만: 이 프로세스에서 작업도 소비

@app.on_event("shutdown")
def _stop_embedded_worker() -> None:
    from .ai_eval import jobs
    jobs.stop_embedded_worker()

@app.on_event("startup")
def _install_db_log_handler() -> None:
    from .ai_eval.ai_log import install_log_handler
    install_log_handler()  # admin 시스템 로그: WARNING+ everywhere, INFO+ for ptssam.*


_voice_log = logging.getLogger("ptssam.voice")
STATIC_DIR = Path(__file__).resolve().parent / "web_static"
BENCHMARK_RUNS_PATH = Path(__file__).resolve().parents[1] / "results" / "stt_jev_benchmark_runs.jsonl"

_state: dict = {}
_voice_model_cache: OrderedDict = OrderedDict()
_voice_model_lock = threading.Lock()
_benchmark_file_lock = threading.Lock()
_benchmark_tts_cache: OrderedDict[str, bytes] = OrderedDict()
_benchmark_tts_client: OpenAI | None = None
_benchmark_tts_lock = threading.Lock()
_benchmark_tts_inflight: dict[str, threading.Event] = {}
_benchmark_tts_model = os.environ.get("BENCHMARK_TTS_MODEL", "gpt-4o-mini-tts")
_benchmark_tts_voice = os.environ.get("BENCHMARK_TTS_VOICE", "marin")
# Judge voices for the practice session: newest TTS snapshot, a distinct natural voice per judge seat.
QUESTION_TTS_MODEL = os.environ.get("QUESTION_TTS_MODEL", "gpt-4o-mini-tts-2025-12-15")
JUDGE_VOICES = {"J1": "cedar", "J2": "marin", "J3": "ash", "J4": "coral", "J5": "sage"}
_ALLOWED_VOICES = set(JUDGE_VOICES.values()) | {"alloy", "ballad", "echo", "fable", "nova", "onyx", "shimmer", "verse"}
_JUDGE_TTS_INSTRUCTIONS = (
    "You are a member of a Korean public-procurement proposal review panel, asking the presenter a question "
    "face to face. Speak natural, native, conversational Korean — like a real person talking across a table, "
    "not reading a script or making an announcement. Calm, attentive, professional; moderate pace with natural "
    "pauses at commas and a slight rise at the end of questions. Pronounce numbers, units and English acronyms "
    "the way Korean professionals say them aloud."
)


def _get_state() -> dict:
    """RAG 인덱스/클라이언트는 무겁기 때문에 프로세스당 한 번만 만든다."""
    if "config" not in _state:
        config = load_config()
        client = OpenAI(api_key=config.openai_api_key)
        pdf_path = Path(config.data_dir) / "raw_sources" / "gyeongbuk_smartfactory_2026.pdf"
        chunks = chunks_from_pdf(str(pdf_path), config.chunk_size_chars, config.chunk_overlap_chars)
        rag = build_index(config, chunks)
        triples = parse_expected_qna(Path(config.data_dir) / "expected_qna.md")
        _state.update(config=config, client=client, rag=rag, triples=triples)
    return _state


def _wav_b64(audio_bytes: bytes) -> str:
    return base64.b64encode(audio_bytes).decode("ascii")


def _ext_from_content_type(content_type: str | None) -> str:
    if not content_type:
        return "webm"
    if "ogg" in content_type:
        return "ogg"
    if "mp4" in content_type or "m4a" in content_type:
        return "mp4"
    if "wav" in content_type:
        return "wav"
    return "webm"


def _to_pcm16_24k_mono(audio_bytes: bytes) -> bytes:
    """브라우저가 보낸 webm/ogg 오디오를 Pipeline B(Realtime)가 요구하는
    PCM16LE/24kHz/mono raw 바이트로 변환한다. (ffmpeg 필요)"""
    proc = subprocess.run(
        ["ffmpeg", "-i", "pipe:0", "-f", "s16le", "-ar", "24000", "-ac", "1", "-loglevel", "error", "pipe:1"],
        input=audio_bytes,
        capture_output=True,
        check=True,
    )
    return proc.stdout


def _pcm16_to_wav_b64(pcm_bytes: bytes, sample_rate: int = 24000) -> str | None:
    """Realtime 응답(raw PCM16 mono)을 브라우저 <audio>가 바로 재생할 수 있는
    WAV 컨테이너로 감싼다."""
    if not pcm_bytes:
        return None
    num_channels = 1
    bits_per_sample = 16
    byte_rate = sample_rate * num_channels * bits_per_sample // 8
    block_align = num_channels * bits_per_sample // 8
    header = b"RIFF" + struct.pack("<I", 36 + len(pcm_bytes)) + b"WAVEfmt "
    header += struct.pack("<IHHIIHH", 16, 1, num_channels, sample_rate, byte_rate, block_align, bits_per_sample)
    header += b"data" + struct.pack("<I", len(pcm_bytes))
    return base64.b64encode(header + pcm_bytes).decode("ascii")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/ai-lab")
def ai_lab_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "ai-lab.html")


_APP_STATIC_DIR = (STATIC_DIR / "app").resolve()
_APP_MEDIA_TYPES = {".js": "text/javascript", ".css": "text/css", ".woff2": "font/woff2",
                    ".svg": "image/svg+xml", ".png": "image/png", ".json": "application/json"}


@app.get("/app/{asset_path:path}")
def app_static(asset_path: str) -> Response:
    """Serve the v11 SPA's modules/styles; rejects traversal and unknown file types."""
    target = (_APP_STATIC_DIR / asset_path).resolve()
    media_type = _APP_MEDIA_TYPES.get(target.suffix.lower())
    if (media_type is None or not target.is_relative_to(_APP_STATIC_DIR)
            or not target.is_file()):
        return Response("Not Found", status_code=404, media_type="text/plain")
    return FileResponse(target, media_type=media_type, headers={"Cache-Control": "no-cache"})


@app.get("/admin")
def admin_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "admin.html")


@app.get("/ptssam-logo.svg")
def brand_logo() -> FileResponse:
    return FileResponse(STATIC_DIR / "ptssam-logo.svg", media_type="image/svg+xml")


@app.get("/stt-benchmark")
def stt_benchmark_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "stt-benchmark.html")


@app.get("/stt-benchmark-auto.js")
def stt_benchmark_auto_js() -> FileResponse:
    return FileResponse(STATIC_DIR / "stt-benchmark-auto.js", media_type="text/javascript")


@app.get("/api/stt-benchmark/models")
def stt_benchmark_models() -> JSONResponse:
    try:
        load_config()
        cloud_available = True
    except Exception:
        cloud_available = False
    model_dir = Path(__file__).resolve().parents[1] / "models" / "voice"
    cache_dir = Path.home() / ".cache" / "huggingface" / "hub"
    has_onnx_text_runtime = bool(importlib.util.find_spec("onnxruntime")) and bool(importlib.util.find_spec("tokenizers"))
    has_sherpa_runtime = bool(importlib.util.find_spec("sherpa_onnx"))
    local = {
        "mlx-whisper": bool(shutil.which("mlx_whisper")),
        "faster-whisper": bool(importlib.util.find_spec("faster_whisper")) and
            (cache_dir / "models--Systran--faster-whisper-small").exists(),
        "faster-whisper-turbo": bool(importlib.util.find_spec("faster_whisper")) and
            (cache_dir / "models--mobiuslabsgmbh--faster-whisper-large-v3-turbo").exists(),
        "sensevoice": has_sherpa_runtime and (model_dir / "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17" / "model.int8.onnx").exists(),
        "zipformer-ko": has_sherpa_runtime and (model_dir / "sherpa-onnx-streaming-zipformer-korean-2024-06-16" / "encoder-epoch-99-avg-1.int8.onnx").exists(),
        "namo-ko": has_onnx_text_runtime and (model_dir / "namo-korean" / "model.onnx").exists() and
            (model_dir / "namo-korean" / "tokenizer.json").exists(),
        "namo-en": has_onnx_text_runtime and (model_dir / "namo-english" / "model.onnx").exists(),
        "namo-multilingual": has_onnx_text_runtime and (model_dir / "namo-multilingual" / "model.onnx").exists(),
        "smart-turn": has_onnx_text_runtime and bool(importlib.util.find_spec("transformers")) and
            (model_dir / "smart-turn" / "smart-turn-v3.2-cpu.onnx").exists(),
        "livekit-turn": has_onnx_text_runtime and (model_dir / "livekit-turn" / "model_quantized.onnx").exists(),
        "laya-multilingual": bool(importlib.util.find_spec("laya")) and
            (model_dir / "laya-multilingual" / "model.safetensors").exists(),
    }
    return JSONResponse({
        "gpt-transcribe": cloud_available,
        "mlx-whisper": bool(shutil.which("mlx_whisper")),
        "je_v_runtime": any(local[key] for key in ("namo-ko", "namo-en", "namo-multilingual", "smart-turn", "livekit-turn", "laya-multilingual")),
        "local_models": local,
    })


@app.get("/api/stt-benchmark/questions")
def stt_benchmark_questions() -> JSONResponse:
    """Return the interview script without loading cloud/API configuration."""
    data_dir = Path(__file__).resolve().parents[1] / "data"
    triples = parse_expected_qna(data_dir / "expected_qna.md")
    english_questions = [
        "Which application type did you choose, new construction or same-level upgrade, and why?",
        "How will you demonstrate that your company is financially sound and sustainable?",
        "How did you verify the supplier's expertise?",
        "How did you decide which production data points to collect?",
        "How did you set your performance indicators, and what supports the baseline and target values?",
        "What makes you confident the system can be built within six months?",
        "What happens if the site inspection finds a mismatch with the proposal?",
        "How have you planned the matching contribution and payment schedule?",
    ]
    questions = [{
        "index": index,
        "juror": juror,
        "question_ko": question,
        "question_en": english_questions[index] if index < len(english_questions) else question,
        "answer": answer,
        "expected_turn": "complete",
    } for index, (juror, question, answer) in enumerate(triples)]
    return JSONResponse({"questions": questions})


def synthesize_judge_question(text: str, judge_key: str | None, *, voice: str | None = None,
                              instructions: str | None = None) -> bytes:
    """Practice-session question audio (cached). Also used to prefetch the likely next question.
    `voice`/`instructions` override the seat defaults for 커스텀 모드 personas (ai_eval.modes.resolve_tts)."""
    voice = voice if voice in _ALLOWED_VOICES else JUDGE_VOICES.get(judge_key or "", JUDGE_VOICES["J2"])
    return _synthesize_benchmark_question(text, "ko", voice=voice, model=QUESTION_TTS_MODEL,
                                          instructions=instructions or _JUDGE_TTS_INSTRUCTIONS)


def _synthesize_benchmark_question(text: str, language: str, *, voice: str | None = None,
                                   model: str | None = None, instructions: str | None = None) -> bytes:
    global _benchmark_tts_client
    voice = voice or _benchmark_tts_voice
    model = model or _benchmark_tts_model
    # instructions are part of the key: the same question in another persona tone is a different clip
    tone = hashlib.sha1((instructions or "").encode("utf-8")).hexdigest()[:10] if instructions else "-"
    cache_key = f"{language}:{model}:{voice}:{tone}:{text}"
    with _benchmark_tts_lock:
        cached = _benchmark_tts_cache.get(cache_key)
        if cached is not None:
            _benchmark_tts_cache.move_to_end(cache_key)
            return cached
        inflight = _benchmark_tts_inflight.get(cache_key)
        if inflight is None:
            # First requester synthesizes; concurrent requests (prefetch vs. the browser) wait for it.
            _benchmark_tts_inflight[cache_key] = threading.Event()
        if _benchmark_tts_client is None:
            config = load_config()
            _benchmark_tts_client = OpenAI(api_key=config.openai_api_key)
        client = _benchmark_tts_client
    if inflight is not None:
        inflight.wait(timeout=30)
        with _benchmark_tts_lock:
            cached = _benchmark_tts_cache.get(cache_key)
        if cached is not None:
            return cached
        return _synthesize_benchmark_question(text, language, voice=voice, model=model, instructions=instructions)
    try:
        return _synthesize_uncached(client, cache_key, text, language, voice, model, instructions)
    finally:
        with _benchmark_tts_lock:
            event = _benchmark_tts_inflight.pop(cache_key, None)
        if event is not None:
            event.set()


def _synthesize_uncached(client, cache_key: str, text: str, language: str, voice: str, model: str,
                         instructions: str | None) -> bytes:

    from .ai_eval.tracing import span
    tts_started = time.perf_counter()
    with span("tts", run_type="tool", inputs={"model": model, "voice": voice, "chars": len(text)}) as tts_run:
        audio_bytes = _tts_request(client, text, language, voice, model, instructions)
        tts_run.outputs({"audio_bytes": len(audio_bytes), "latency_ms": round((time.perf_counter() - tts_started) * 1000)})
    _voice_log.info("TTS %s/%s: %d chars -> %d bytes in %dms", model, voice, len(text), len(audio_bytes),
                    round((time.perf_counter() - tts_started) * 1000))
    with _benchmark_tts_lock:
        _benchmark_tts_cache[cache_key] = audio_bytes
        _benchmark_tts_cache.move_to_end(cache_key)
        while len(_benchmark_tts_cache) > 512:
            _benchmark_tts_cache.popitem(last=False)
    return audio_bytes


def _tts_request(client, text: str, language: str, voice: str, model: str, instructions: str | None) -> bytes:
    speech = client.audio.speech.create(
        model=model,
        voice=voice,
        input=text,
        instructions=instructions or (
            "Speak in Korean with natural native pronunciation. Use a warm, composed, "
            "professional interviewer tone, moderate pace, and conversational intonation. "
            "Do not sound like a formal announcement."
            if language == "ko" else
            "Speak in natural English with a warm, composed, professional interviewer tone, "
            "moderate pace, and conversational intonation."
        ),
        response_format="mp3",
    )
    return speech.read()


@app.post("/api/stt-benchmark/question-audio")
async def stt_benchmark_question_audio(text: str = Form(...), language: str = Form(...),
                                      judge_key: str = Form(""), round_id: str = Form("")) -> Response:
    """Generate and cache natural-sounding question prompts; only prompt text is sent to TTS."""
    if language not in ("ko", "en"):
        return Response("지원하지 않는 언어입니다.", status_code=400, media_type="text/plain")
    text = text.strip()
    if not text or len(text) > 1000:
        return Response("질문은 1,000자 이내로 입력해 주세요.", status_code=400, media_type="text/plain")
    try:
        if judge_key and language == "ko":
            if judge_key not in JUDGE_VOICES:
                return Response("알 수 없는 심사위원입니다.", status_code=400, media_type="text/plain")
            tts = None
            if round_id:   # 커스텀 모드: this round's persona voice and tone (owner-checked)
                from .ai_eval import modes
                from .ai_eval.lab_auth import current_user
                state = await asyncio.to_thread(modes.mode_state, round_id[:64], current_user.get(), check_owner=True)
                tts = modes.resolve_tts(state, judge_key, _JUDGE_TTS_INSTRUCTIONS)
            if tts:
                audio_bytes = await asyncio.to_thread(synthesize_judge_question, text, judge_key,
                                                      voice=tts[0], instructions=tts[1])
            else:
                audio_bytes = await asyncio.to_thread(synthesize_judge_question, text, judge_key)
        else:
            audio_bytes = await asyncio.to_thread(_synthesize_benchmark_question, text, language)
    except Exception as exc:
        return Response(f"TTS 생성 실패: {exc}", status_code=502, media_type="text/plain")
    return Response(audio_bytes, media_type="audio/mpeg", headers={"Cache-Control": "no-store"})


@app.post("/api/stt-benchmark/partial")
async def stt_benchmark_partial(audio: UploadFile, language: str = Form(...),
                                model: str = Form(...)) -> JSONResponse:
    """Fast local prefix transcription for the live transcript preview."""
    if language not in ("ko", "en"):
        return JSONResponse({"error": "한국어 또는 영어를 선택해 주세요."}, status_code=400)
    allowed = {"zipformer-ko", "sensevoice", "faster-whisper"}
    if model not in allowed or (model == "zipformer-ko" and language != "ko"):
        return JSONResponse({"error": "현재 언어에서 사용할 수 없는 실시간 STT 모델입니다."}, status_code=400)
    audio_bytes = await audio.read()
    if not audio_bytes:
        return JSONResponse({"error": "분석할 오디오가 아직 없습니다."}, status_code=400)
    if len(audio_bytes) > 25 * 1024 * 1024:
        return JSONResponse({"error": "실시간 오디오가 25MB를 넘었습니다."}, status_code=413)
    started = time.perf_counter()
    try:
        text = await asyncio.to_thread(_local_transcribe, model, audio_bytes, language, log=False)
        return JSONResponse({"model": model, "text": text,
                             "seconds": round(time.perf_counter() - started, 3),
                             "partial": True})
    except Exception as exc:
        return JSONResponse({"model": model, "error": str(exc)}, status_code=500)


@app.post("/api/stt-benchmark/turn-decision")
async def stt_benchmark_turn_decision(audio: UploadFile, language: str = Form(...),
                                      selected_jev_models: str = Form("")) -> JSONResponse:
    """Run the selected local JEV candidates on a silence boundary for live evaluation."""
    if language not in ("ko", "en"):
        return JSONResponse({"error": "한국어 또는 영어를 선택해 주세요."}, status_code=400)
    audio_bytes = await audio.read()
    if not audio_bytes:
        return JSONResponse({"error": "분석할 오디오가 비어 있습니다."}, status_code=400)
    # sensevoice: ~0.8s for a 24s answer and keeps nearly all content; zipformer-ko dropped most of it.
    stt_model = os.environ.get("TURN_DECISION_STT_MODEL", "sensevoice")
    started = time.perf_counter()
    try:
        text = await asyncio.to_thread(_local_transcribe, stt_model, audio_bytes, language)
    except Exception as exc:
        return JSONResponse({"error": f"빠른 STT 실패 ({stt_model}): {exc}"}, status_code=500)
    stt_seconds = round(time.perf_counter() - started, 3)
    supported_jev = {
        "namo-ko", "namo-en", "namo-multilingual", "smart-turn",
        "livekit-turn", "laya-multilingual",
    }
    jev_models = [model for model in selected_jev_models.split(",") if model in supported_jev]
    jev_models = [model for model in jev_models
                  if not (language == "ko" and model == "namo-en")
                  and not (language == "en" and model == "namo-ko")]
    jev_started = time.perf_counter()
    decisions = []
    for model in jev_models:
        decisions.append(await asyncio.to_thread(_run_jev_model, model, text, audio_bytes, language))
    jev_seconds = round(time.perf_counter() - jev_started, 3)
    result = {
        "model": stt_model, "text": text, "seconds": stt_seconds, "cer": None,
        "jev_rule": _jev_rule_trace(text) if language == "ko" else {
            "choice": "unavailable", "confidence": 0.0,
            "reason": "현재 규칙 baseline은 한국어 전용입니다."},
        "jev_models": decisions,
    }
    results = [result]
    turn_decision = _benchmark_turn_decision(results)
    return JSONResponse({"results": results, "turn_decision": turn_decision,
                         "fast_path_seconds": round(time.perf_counter() - started, 3),
                         "components": {"stt_seconds": stt_seconds, "jev_seconds": jev_seconds,
                                        "jev_models": jev_models}})


def _benchmark_normalize(text: str) -> str:
    normalized = unicodedata.normalize("NFC", text).lower()
    return re.sub(r"[^0-9a-z가-힣]", "", normalized)


def _character_error_rate(reference: str, hypothesis: str) -> float:
    ref = _benchmark_normalize(reference)
    hyp = _benchmark_normalize(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    previous = list(range(len(hyp) + 1))
    for row, ref_char in enumerate(ref, start=1):
        current = [row]
        for col, hyp_char in enumerate(hyp, start=1):
            current.append(min(current[-1] + 1, previous[col] + 1,
                               previous[col - 1] + (ref_char != hyp_char)))
        previous = current
    return previous[-1] / len(ref)


def _jev_rule_trace(text: str) -> dict:
    """Explainable rule baseline copied from the handover's Korean turn rules.

    This is not the Namo neural model; keep the distinction explicit in responses.
    """
    raw = (text or "").strip()
    if not re.search(r"[가-힣]", raw):
        return {"choice": "unavailable", "confidence": 0.0,
                "reason": "한국어 전사가 없어 한국어 턴 규칙을 적용하지 않았습니다."}
    cleaned = re.sub(r"[.,!?…~·\s]+$", "", raw).strip()
    if len(cleaned) < 4:
        return {"choice": "undetermined", "confidence": 0.0,
                "reason": "전사 길이가 짧아 판단을 보류했습니다."}
    clarification = ("다시 한번 말씀", "다시 말씀해", "질문을 다시", "무슨 말씀",
                     "말씀하시는 건가요", "산정 기준을 말씀", "이해하지 못했", "질문이 무엇")
    thinking = ("생각해 보겠습니다", "생각해보겠습니다", "고민해 보겠습니다", "고민해보겠습니다",
                "검토해 보겠습니다", "검토해보겠습니다", "잠시만요", "잠깐만요", "그러니까", "그니까")
    incomplete = ("목표는", "사업은", "부분은", "핵심은", "핵심", "기준은", "결과는",
                  "방법은", "계획은", "내용은", "데이터를", "시간을", "불량률을", "납품률을",
                  "설비를", "통해", "위해", "대해", "해서", "에서", "으로", "는데", "지만",
                  "니까", "면서", "거나", "자면")
    complete = ("이상입니다", "마치겠습니다", "끝입니다", "감사합니다", "맞습니다", "그렇습니다",
                "진행하겠습니다", "낮추겠습니다", "줄이겠습니다", "것입니다", "됩니다", "입니다",
                "습니다", "겠습니다", "해요", "예요", "이에요")
    if raw.endswith("?") or cleaned.endswith(("건가요", "신가요", "시겠어요", "실까요", "습니까", "나요", "까요")) or any(p in cleaned for p in clarification):
        return {"choice": "clarification", "confidence": 0.88,
                "reason": "질문형 종결 또는 질문 재확인 표현이 전사에서 감지됐습니다."}
    tail = cleaned[-20:]
    if any(p in tail for p in thinking):
        return {"choice": "continuing", "confidence": 0.88,
                "reason": "생각·검토·잠시 대기 표현이 마지막 20자에서 감지됐습니다."}
    if (raw.endswith(("...", "…")) and len(cleaned) >= 8):
        return {"choice": "continuing", "confidence": 0.85,
                "reason": "말줄임 표현으로 문장이 열린 상태라고 판단했습니다."}
    if len(cleaned) <= 20 and not cleaned.endswith(("다", "요", "죠", "까")):
        if cleaned.endswith(incomplete) or (
            not cleaned.endswith(("대응", "진행", "구축", "운영", "완료"))
            and cleaned.endswith(("는", "은", "이", "가", "을", "를", "과", "와", "의", "로", "고", "며"))
        ):
            return {"choice": "continuing", "confidence": 0.85,
                    "reason": "짧은 전사가 조사·연결어미·미완성 종결 표현으로 끝납니다."}
    if cleaned.endswith(complete):
        return {"choice": "complete", "confidence": 0.86,
                "reason": "전사의 마지막 어절이 완결 종결 표현 목록과 일치합니다."}
    return {"choice": "undetermined", "confidence": 0.0,
            "reason": "완결·계속·재확인 규칙이 뚜렷하게 일치하지 않아 판단을 보류했습니다."}


def _voice_models_dir() -> Path:
    return Path(__file__).resolve().parents[1] / "models" / "voice"


def _cached_voice_model(key: str, factory):
    with _voice_model_lock:
        if key in _voice_model_cache:
            _voice_model_cache.move_to_end(key)
            return _voice_model_cache[key]
        while len(_voice_model_cache) >= 3:
            _voice_model_cache.popitem(last=False)
            gc.collect()
        _voice_model_cache[key] = factory()
        return _voice_model_cache[key]


def _decode_audio_16k(audio_bytes: bytes):
    import numpy as np

    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", "pipe:0",
         "-f", "f32le", "-ar", "16000", "-ac", "1", "pipe:1"],
        input=audio_bytes, capture_output=True, check=True, timeout=45,
    )
    # Own the samples in a writable allocation. Some native feature extractor
    # builds segfault when handed a read-only view backed by subprocess bytes.
    return np.frombuffer(proc.stdout, dtype=np.float32).copy()


def _local_transcribe(model: str, audio_bytes: bytes, language: str, *, log: bool = True,
                      hotwords: Sequence[str] | None = None) -> str:
    """`hotwords`: 제안 용어 사전의 상위 용어(점수 순). faster-whisper 최종 STT에만 힌트로 쓴다.
    넘기지 않으면(벤치마크 · 라이브 미리보기) 예전과 똑같이 동작한다."""
    if not log:  # live partial previews (every ~second): neither logged nor traced
        return _local_transcribe_raw(model, audio_bytes, language, hotwords=hotwords)
    from .ai_eval.tracing import span
    started = time.perf_counter()
    with span("stt", run_type="tool", inputs={"model": model, "audio_bytes": len(audio_bytes), "language": language,
                                              "hotword_terms": len(hotwords or ())}) as run:
        text = _local_transcribe_raw(model, audio_bytes, language, hotwords=hotwords)
        run.outputs({"chars": len(text), "latency_ms": round((time.perf_counter() - started) * 1000)})
    if log:
        _voice_log.info("STT %s: %d audio bytes -> %d chars in %dms", model, len(audio_bytes), len(text),
                        round((time.perf_counter() - started) * 1000))
    return text


# faster-whisper models for the final (scoring) transcript: name -> (HF cache repo, default CPU threads).
# "faster-whisper-turbo" is whisper large-v3-turbo in CTranslate2 int8: more accurate Korean than small,
# ~4s for a 23s answer on 8 threads (M5, 2026-11-13). Runs off the request path.
FASTER_WHISPER_MODELS = {
    "faster-whisper": ("Systran--faster-whisper-small", 4),
    "faster-whisper-turbo": ("mobiuslabsgmbh--faster-whisper-large-v3-turbo", 8),
}


@lru_cache(maxsize=8)
def _transcribe_hint_parameter(engine_type: type) -> str:
    """설치된 faster-whisper가 `hotwords`를 받으면 그것을, 아니면 `initial_prompt`를 쓴다(1.2.1은 hotwords 지원)."""
    try:
        parameters = inspect.signature(engine_type.transcribe).parameters
    except (TypeError, ValueError):
        return "initial_prompt"
    return "hotwords" if "hotwords" in parameters else "initial_prompt"


def _whisper_hint_options(engine, terms: Sequence[str]) -> dict:
    """용어 목록 → transcribe() 키워드 인자. Whisper가 프롬프트를 223토큰에서 자르므로 실제 토크나이저로 200토큰 안에 맞춘다."""
    from .ai_eval.term_dictionary import hotword_prompt

    tokenizer = getattr(engine, "hf_tokenizer", None)
    count = None
    if tokenizer is not None and hasattr(tokenizer, "encode"):
        def count(text: str) -> int:
            return len(tokenizer.encode(" " + text, add_special_tokens=False).ids)
    prompt = hotword_prompt(terms, count_tokens=count)
    return {_transcribe_hint_parameter(type(engine)): prompt} if prompt else {}


def _local_transcribe_raw(model: str, audio_bytes: bytes, language: str, *,
                          hotwords: Sequence[str] | None = None) -> str:
    import numpy as np

    samples = _decode_audio_16k(audio_bytes)
    model_dir = _voice_models_dir()
    if model in FASTER_WHISPER_MODELS:
        from faster_whisper import WhisperModel

        repo, threads = FASTER_WHISPER_MODELS[model]
        cache = Path.home() / ".cache" / "huggingface" / "hub" / f"models--{repo}" / "snapshots"
        snapshots = sorted(cache.glob("*"), key=lambda path: path.stat().st_mtime, reverse=True)
        if not snapshots:
            raise RuntimeError(f"{model} 가중치 캐시를 찾지 못했습니다 ({repo}).")
        threads = int(os.environ.get("PTSSAM_FINAL_STT_THREADS", threads))
        engine = _cached_voice_model(
            model,
            lambda: WhisperModel(str(snapshots[0]), device="cpu", compute_type="int8", cpu_threads=threads),
        )
        hints = _whisper_hint_options(engine, hotwords) if hotwords else {}
        segments, _ = engine.transcribe(samples, language=language, beam_size=1, vad_filter=False, **hints)
        return " ".join(part.text.strip() for part in segments).strip()

    if model == "sensevoice":
        import sherpa_onnx

        folder = model_dir / "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"
        engine = _cached_voice_model(
            "sensevoice",
            lambda: sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=str(folder / "model.int8.onnx"), tokens=str(folder / "tokens.txt"),
                num_threads=4, sample_rate=16000, feature_dim=80, provider="cpu",
                language="ko" if language == "ko" else "en", use_itn=True,
            ),
        )
        stream = engine.create_stream()
        stream.accept_waveform(16000, samples)
        engine.decode_stream(stream)
        result = stream.result
        return (result if isinstance(result, str) else result.text).strip()

    if model == "zipformer-ko":
        if language != "ko":
            raise RuntimeError("현재 내려받은 Zipformer 체크포인트는 한국어 전용입니다.")
        import sherpa_onnx

        folder = model_dir / "sherpa-onnx-streaming-zipformer-korean-2024-06-16"
        engine = _cached_voice_model(
            "zipformer-ko",
            lambda: sherpa_onnx.OnlineRecognizer.from_transducer(
                tokens=str(folder / "tokens.txt"),
                encoder=str(folder / "encoder-epoch-99-avg-1.int8.onnx"),
                decoder=str(folder / "decoder-epoch-99-avg-1.int8.onnx"),
                joiner=str(folder / "joiner-epoch-99-avg-1.int8.onnx"),
                bpe_vocab=str(folder / "bpe.model"), modeling_unit="bpe",
                num_threads=4, sample_rate=16000, feature_dim=80,
                decoding_method="greedy_search", provider="cpu",
            ),
        )
        stream = engine.create_stream()
        for offset in range(0, len(samples), 3200):
            stream.accept_waveform(16000, samples[offset:offset + 3200])
            while engine.is_ready(stream):
                engine.decode_stream(stream)
        stream.input_finished()
        while engine.is_ready(stream):
            engine.decode_stream(stream)
        result = engine.get_result(stream)
        return (result if isinstance(result, str) else result.text).strip()

    raise ValueError(f"지원하지 않는 로컬 STT 모델입니다: {model}")


def _namo_result(model: str, text: str) -> dict:
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer

    folder_name = {"namo-ko": "namo-korean", "namo-en": "namo-english",
                   "namo-multilingual": "namo-multilingual"}[model]
    folder = _voice_models_dir() / folder_name
    def create():
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        return Tokenizer.from_file(str(folder / "tokenizer.json")), ort.InferenceSession(
            str(folder / "model.onnx"), sess_options=options, providers=["CPUExecutionProvider"]
        )
    tokenizer, session = _cached_voice_model(model, create)
    encoded = tokenizer.encode(text)
    logits = session.run(None, {
        "input_ids": np.asarray([encoded.ids], dtype=np.int64),
        "attention_mask": np.asarray([encoded.attention_mask], dtype=np.int64),
    })[0][0]
    probs = np.exp(logits - np.max(logits))
    probs = probs / probs.sum()
    label = int(np.argmax(probs))
    choice = "complete" if label == 1 else "continuing"
    return {"model": model, "choice": choice, "confidence": float(probs[label]),
            "reason": f"Namo 분류 결과 {choice}; complete 확률 {float(probs[1]):.3f} (FP32 ONNX)."}


def _livekit_turn_result(text: str, language: str) -> dict:
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer

    folder = _voice_models_dir() / "livekit-turn"
    def create():
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        return Tokenizer.from_file(str(folder / "tokenizer.json")), ort.InferenceSession(
            str(folder / "model_quantized.onnx"), sess_options=options, providers=["CPUExecutionProvider"]
        )
    tokenizer, session = _cached_voice_model("livekit-turn", create)
    prompt = f"<|im_start|>assistant\nThe evaluator asked the presenter to answer the question.<|im_end|>\n<|im_start|>user\n{text}"
    ids = np.asarray([tokenizer.encode(prompt, add_special_tokens=False).ids[-128:]], dtype=np.int64)
    output = session.run(None, {"input_ids": ids})[0]
    # This is a causal LM head: the final position contains logits over the
    # vocabulary, not a scalar turn score. Use the probability of the
    # conversation end token (<|im_end|>, id 2) as the EoT signal.
    logits = output[0, -1].astype(np.float64)
    logits -= logits.max()
    probs = np.exp(logits)
    probs /= probs.sum()
    p_eot = float(probs[2])
    threshold = 0.0156  # Korean calibration from the handover; not calibrated for this local test set.
    choice = "complete" if p_eot >= threshold else "continuing"
    return {"model": "livekit-turn", "choice": choice,
            "confidence": p_eot if choice == "complete" else 1.0 - p_eot, "probability": p_eot,
            "reason": f"LiveKit p(EoT)={p_eot:.4f}, 비교 임계값={threshold:.4f}; 질문 문맥은 기본 시험 문장으로 고정했습니다."}


def _smart_turn_result(audio_bytes: bytes) -> dict:
    # transformers' audio feature extractor can segfault in-process alongside
    # this app's native audio libraries on macOS; isolate the inference worker.
    import sys
    worker = Path(__file__).with_name("smart_turn_worker.py")
    proc = subprocess.run(
        [sys.executable, str(worker), str(_voice_models_dir() / "smart-turn" / "smart-turn-v3.2-cpu.onnx")],
        input=audio_bytes, capture_output=True, check=True, timeout=45,
    )
    payload = json.loads(proc.stdout.decode("utf-8"))
    probability = float(payload["probability"])
    choice = "complete" if probability > 0.5 else "continuing"
    return {"model": "smart-turn", "choice": choice, "confidence": probability,
            "reason": f"오디오 prosody 분류 p(complete)={probability:.3f}; 한국어 미완성 구절 오판 가능성이 있어 단독 종료 신호로 사용하지 않습니다."}


def _laya_turn_result(text: str, language: str) -> dict:
    import sys

    worker = Path(__file__).with_name("laya_turn_worker.py")
    proc = subprocess.run(
        [sys.executable, str(worker), str(_voice_models_dir() / "laya-multilingual"), language],
        input=text.encode("utf-8"), capture_output=True, check=True, timeout=90,
    )
    answer = json.loads(proc.stdout.decode("utf-8"))
    choice = answer.get("choice", "undetermined")
    probs = answer.get("probabilities", {})
    confidence = float(probs.get(choice, answer.get("confidence", 0.0)) or 0.0)
    return {"model": "laya-multilingual", "choice": choice, "confidence": confidence,
            "reason": f"Laya multilingual typed decision: {choice}. 별도 JEV 학습/보정 전의 zero-shot 결과입니다."}


def _run_jev_model(model: str, text: str, audio_bytes: bytes, language: str) -> dict:
    started = time.perf_counter()
    try:
        if model == "namo-ko":
            if language != "ko":
                raise RuntimeError("Namo Korean은 한국어 전용입니다.")
            result = _namo_result(model, text)
        elif model in ("namo-en", "namo-multilingual"):
            if model == "namo-en" and language != "en":
                raise RuntimeError("Namo English는 영어 전용입니다.")
            result = _namo_result(model, text)
        elif model == "livekit-turn":
            result = _livekit_turn_result(text, language)
        elif model == "smart-turn":
            result = _smart_turn_result(audio_bytes)
        elif model == "laya-multilingual":
            result = _laya_turn_result(text, language)
        else:
            raise ValueError(f"지원하지 않는 JEV 모델입니다: {model}")
        result["seconds"] = round(time.perf_counter() - started, 3)
        return result
    except Exception as exc:
        return {"model": model, "error": str(exc), "seconds": round(time.perf_counter() - started, 3)}


def _run_benchmark_model(model: str, audio_bytes: bytes, filename: str,
                          language: str, expected_text: str) -> dict:
    started = time.perf_counter()
    try:
        if model in ("faster-whisper", "faster-whisper-turbo", "sensevoice", "zipformer-ko"):
            text = _local_transcribe(model, audio_bytes, language)
        elif model == "gpt-transcribe":
            config = load_config()
            client = OpenAI(api_key=config.openai_api_key)
            file_obj = io.BytesIO(audio_bytes)
            file_obj.name = filename
            response = client.audio.transcriptions.create(
                model="gpt-transcribe", file=file_obj, languages=[language]
            )
            text = response.text
        elif model == "mlx-whisper":
            executable = shutil.which("mlx_whisper")
            if not executable:
                raise RuntimeError("이 컴퓨터에서 mlx_whisper 실행 파일을 찾지 못했습니다.")
            shebang = Path(executable).read_text(encoding="utf-8").splitlines()[0]
            python = shebang[2:] if shebang.startswith("#!") else "python3"
            with tempfile.TemporaryDirectory(prefix="ptssam-stt-") as temp_dir:
                input_path = Path(temp_dir) / "answer.wav"
                output_dir = Path(temp_dir) / "out"
                output_dir.mkdir()
                subprocess.run(
                    ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", "pipe:0",
                     "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(input_path)],
                    input=audio_bytes, capture_output=True, check=True, timeout=30,
                )
                subprocess.run(
                    [python, executable, "--model", "mlx-community/whisper-large-v3-turbo-q4",
                     "--language", language, "--output-format", "json", "--output-dir",
                     str(output_dir), "--verbose", "False", str(input_path)],
                    capture_output=True, text=True, check=True, timeout=180,
                )
                result = json.loads((output_dir / "answer.json").read_text(encoding="utf-8"))
                text = result.get("text", "").strip()
        else:
            raise ValueError("지원하지 않는 모델입니다.")
        elapsed = time.perf_counter() - started
        return {
            "model": model, "text": text, "seconds": round(elapsed, 3),
            "cer": round(_character_error_rate(expected_text, text), 4) if expected_text.strip() else None,
            "jev_rule": _jev_rule_trace(text) if language == "ko" else {
                "choice": "unavailable", "confidence": 0.0,
                "reason": "현재 JEV 규칙 baseline은 한국어 전용입니다."},
        }
    except Exception as exc:
        return {"model": model, "error": str(exc),
                "seconds": round(time.perf_counter() - started, 3)}


def _benchmark_turn_decision(results: list[dict]) -> dict:
    """Use Smart Turn as the audio-first controller, then fall back to JEV votes."""
    seen: set[str] = set()
    votes: list[dict] = []
    for result in results:
        if result.get("error"):
            continue
        baseline = result.get("jev_rule") or {}
        if baseline and "rule-baseline" not in seen and baseline.get("choice") not in (None, "unavailable", "undetermined"):
            votes.append({"model": "rule-baseline", **baseline})
            seen.add("rule-baseline")
        for decision in result.get("jev_models", []):
            model = decision.get("model")
            if not model or model in seen or decision.get("error"):
                continue
            if decision.get("choice") in ("complete", "continuing", "clarification"):
                votes.append(decision)
                seen.add(model)
    smart_turn = next((vote for vote in votes if vote.get("model") == "smart-turn"), None)
    if smart_turn:
        choice = smart_turn["choice"]
        return {"choice": choice, "controller": "smart-turn", "votes": votes,
                "reason": f"Smart Turn 오디오 판정이 자동 종료 기준입니다: {choice}."}
    complete = sum(vote["choice"] == "complete" for vote in votes)
    continuing = sum(vote["choice"] == "continuing" for vote in votes)
    clarification = sum(vote["choice"] == "clarification" for vote in votes)
    if clarification > max(complete, continuing):
        choice = "clarification"
    elif complete > continuing:
        choice = "complete"
    elif continuing > complete:
        choice = "continuing"
    else:
        choice = "undetermined"
    return {"choice": choice, "controller": "majority-vote", "votes": votes,
            "reason": f"완결 {complete}표 · 계속 {continuing}표 · 재질문 {clarification}표로 판정했습니다."}


def _save_stt_benchmark_run(record: dict) -> None:
    BENCHMARK_RUNS_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _benchmark_file_lock, BENCHMARK_RUNS_PATH.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def _benchmark_report(records: list[dict], session_id: str) -> dict:
    stt_rows: dict[str, dict] = {}
    jev_rows: dict[str, dict] = {}
    combo_rows: dict[str, dict] = {}

    def add(row_map: dict, key: str, seconds: float | None, cer: float | None = None,
            choice: str | None = None, expected: str | None = None) -> None:
        row = row_map.setdefault(key, {"samples": 0, "seconds": [], "cers": [],
                                        "exact_matches": 0, "expected_count": 0, "correct": 0})
        if seconds is not None:
            row["seconds"].append(float(seconds))
        row["samples"] += 1
        if cer is not None:
            row["cers"].append(float(cer))
            if cer == 0:
                row["exact_matches"] += 1
        if choice is not None and expected is not None:
            row["expected_count"] += 1
            row["correct"] += int(choice == expected)

    for record in records:
        expected_turn = record.get("expected_turn")
        for result in record.get("results", []):
            model = result.get("model", "unknown")
            add(stt_rows, model, result.get("seconds"), result.get("cer"))
            for decision in result.get("jev_models", []):
                jev = decision.get("model", "unknown")
                if decision.get("error"):
                    continue
                add(jev_rows, jev, decision.get("seconds"), choice=decision.get("choice"), expected=expected_turn)
                if jev != "smart-turn":  # audio-only JEV is not tied to an STT transcript.
                    add(combo_rows, f"{model} × {jev}", decision.get("seconds"),
                        choice=decision.get("choice"), expected=expected_turn)

    fast_rows = [record for record in records if record.get("fast_decision")]
    fast_seconds = [record["fast_decision"].get("fast_path_seconds") for record in fast_rows
                    if record["fast_decision"].get("fast_path_seconds") is not None]
    response_seconds = [record["fast_decision"].get("response_seconds") for record in fast_rows
                        if record["fast_decision"].get("response_seconds") is not None]
    fast_labeled = [record for record in fast_rows if record.get("expected_turn")]
    fast_correct = sum(record["fast_decision"].get("choice") == record.get("expected_turn")
                       for record in fast_labeled)

    def finish(row_map: dict, *, rank_by: str) -> list[dict]:
        finished = []
        for name, row in row_map.items():
            seconds = row["seconds"]
            cers = row["cers"]
            ordered_seconds = sorted(seconds)
            median_seconds = (ordered_seconds[len(ordered_seconds) // 2] if len(ordered_seconds) % 2
                              else (ordered_seconds[len(ordered_seconds) // 2 - 1] + ordered_seconds[len(ordered_seconds) // 2]) / 2) if ordered_seconds else None
            finished.append({
                "model": name,
                "samples": row["samples"],
                "avg_seconds": round(sum(seconds) / len(seconds), 3) if seconds else None,
                "warm_avg_seconds": round(sum(seconds[1:]) / len(seconds[1:]), 3) if len(seconds) > 1 else None,
                "median_seconds": round(median_seconds, 3) if median_seconds is not None else None,
                "avg_cer": round(sum(cers) / len(cers), 4) if cers else None,
                "exact_matches": row["exact_matches"],
                "turn_accuracy": round(row["correct"] / row["expected_count"], 4) if row["expected_count"] else None,
                "labeled_turns": row["expected_count"],
            })
        if rank_by == "cer":
            finished.sort(key=lambda row: (row["avg_cer"] is None, row["avg_cer"] or 0, row["avg_seconds"] or 0))
        elif rank_by == "turn_accuracy":
            finished.sort(key=lambda row: (row["turn_accuracy"] is None, -(row["turn_accuracy"] or 0), row["avg_seconds"] or 0))
        else:
            finished.sort(key=lambda row: (row["avg_seconds"] is None, row["avg_seconds"] or 0))
        return finished

    return {
        "session_id": session_id,
        "runs": len(records),
        "saved_to": str(BENCHMARK_RUNS_PATH),
        "stt_models": finish(stt_rows, "cer"),
        "jev_models": finish(jev_rows, "turn_accuracy"),
        "stt_jev_combinations": finish(combo_rows, "turn_accuracy"),
        "fast_turn_path": {
            "samples": len(fast_rows),
            "avg_seconds": round(sum(fast_seconds) / len(fast_seconds), 3) if fast_seconds else None,
            "avg_after_silence_seconds": round(sum(response_seconds) / len(response_seconds), 3) if response_seconds else None,
            "turn_accuracy": round(fast_correct / len(fast_labeled), 4) if fast_labeled else None,
        },
        "limits": ["STT 순위는 기준 대본이 입력된 샘플만 CER에 반영합니다.",
                   "JEV 정답률은 각 시험 항목의 expected_turn 라벨을 사용합니다."],
    }


@app.post("/api/stt-benchmark")
async def run_stt_benchmark(audio: UploadFile, language: str = Form(...),
                            expected_text: str = Form(""),
                            selected_models: str = Form(...),
                            selected_jev_models: str = Form(""),
                            session_id: str = Form("manual"),
                            turn_number: int = Form(0),
                            question_id: int = Form(-1),
                            expected_turn: str = Form("complete"),
                            question: str = Form(""),
                            fast_decision: str = Form("{}")) -> JSONResponse:
    if language not in ("ko", "en"):
        return JSONResponse({"error": "한국어 또는 영어를 선택해 주세요."}, status_code=400)
    audio_bytes = await audio.read()
    if not audio_bytes:
        return JSONResponse({"error": "녹음 파일이 비어 있습니다."}, status_code=400)
    if len(audio_bytes) > 25 * 1024 * 1024:
        return JSONResponse({"error": "녹음은 25MB 이하로 해 주세요."}, status_code=413)
    supported_stt = ("gpt-transcribe", "mlx-whisper", "faster-whisper", "faster-whisper-turbo", "sensevoice", "zipformer-ko")
    models = [m for m in selected_models.split(",") if m in supported_stt]
    if not models:
        return JSONResponse({"error": "비교할 STT 모델을 선택해 주세요."}, status_code=400)
    filename = audio.filename or "answer.webm"
    # Models run sequentially to avoid loading several 0.2–1.1 GB engines at once
    # and to keep per-model latency from being distorted by CPU contention.
    results = []
    for model in models:
        results.append(await asyncio.to_thread(
            _run_benchmark_model, model, audio_bytes, filename, language, expected_text
        ))
    supported_jev = ("namo-ko", "namo-en", "namo-multilingual", "smart-turn", "livekit-turn", "laya-multilingual")
    jev_models = [m for m in selected_jev_models.split(",") if m in supported_jev]
    smart_turn_assigned = False
    for result in results:
        if result.get("error"):
            continue
        result["jev_models"] = []
        for jev_model in jev_models:
            if jev_model == "smart-turn" and smart_turn_assigned:
                continue
            decision = await asyncio.to_thread(
                _run_jev_model, jev_model, result.get("text", ""), audio_bytes, language
            )
            result["jev_models"].append(decision)
            if jev_model == "smart-turn":
                smart_turn_assigned = True
    turn_decision = _benchmark_turn_decision(results)
    try:
        fast_decision_data = json.loads(fast_decision) if fast_decision else {}
    except json.JSONDecodeError:
        fast_decision_data = {}
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "session_id": session_id or "manual",
        "turn_number": turn_number,
        "question_id": question_id,
        "language": language,
        "expected_text": expected_text,
        "expected_turn": expected_turn,
        "question": question,
        "fast_decision": fast_decision_data,
        "selected_models": models,
        "selected_jev_models": jev_models,
        "turn_decision": turn_decision,
        "results": results,
    }
    try:
        await asyncio.to_thread(_save_stt_benchmark_run, record)
        saved = True
    except OSError:
        saved = False
    return JSONResponse({"results": results, "turn_decision": turn_decision,
                         "saved": saved, "session_id": record["session_id"]})


@app.get("/api/stt-benchmark/report")
def stt_benchmark_report(session_id: str) -> JSONResponse:
    if not BENCHMARK_RUNS_PATH.exists():
        return JSONResponse(_benchmark_report([], session_id))
    records = []
    with _benchmark_file_lock, BENCHMARK_RUNS_PATH.open("r", encoding="utf-8") as handle:
        for line in handle:
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if record.get("session_id") == session_id:
                records.append(record)
    return JSONResponse(_benchmark_report(records, session_id))


@app.get("/api/jurors")
def list_jurors() -> JSONResponse:
    return JSONResponse(
        {"jurors": [{"key": j.key, "name": j.name, "focus": j.focus} for j in JURORS.values()]}
    )


@app.post("/api/seed")
def seed_question(juror_key: str = Form(...)) -> JSONResponse:
    state = _get_state()
    seed = next((q for jk, q, _ in state["triples"] if jk == juror_key), None)
    question = seed or "준비하신 사업계획에 대해 간단히 설명해 주시겠습니까?"
    tts = speak_question(state["client"], state["config"], question)
    return JSONResponse(
        {
            "question": question,
            "juror": juror_key,
            "audio_base64": _wav_b64(tts.audio_bytes),
        }
    )


@app.post("/api/turn")
async def turn(
    audio: UploadFile, juror_key: str = Form(...), mode: str = Form("compare")
) -> JSONResponse:
    if mode not in ("a", "b", "compare"):
        mode = "compare"

    state = _get_state()
    audio_bytes = await audio.read()
    ext = _ext_from_content_type(audio.content_type)

    result: dict = {"stt_text": None, "pipeline_a": None, "pipeline_b": None}

    if mode in ("a", "compare"):
        stt_result = transcribe(state["client"], state["config"], audio_bytes, filename=f"answer.{ext}")
        result["stt_text"] = stt_result.text
        followup = generate_followup(
            state["client"], state["config"], state["rag"], stt_result.text, juror_key
        )
        tts_seconds = 0.0
        audio_b64: str | None = None
        if followup.question:
            tts = speak_question(state["client"], state["config"], followup.question)
            tts_seconds = tts.seconds
            audio_b64 = _wav_b64(tts.audio_bytes)
        total = stt_result.seconds + followup.retrieve_seconds + followup.generate_seconds + tts_seconds
        result["pipeline_a"] = {
            "followup_question": followup.question,
            "citation": followup.citation,
            "audio_base64": audio_b64,
            "latencies": {
                "stt": round(stt_result.seconds, 2),
                "retrieve": round(followup.retrieve_seconds, 2),
                "generate": round(followup.generate_seconds, 2),
                "tts": round(tts_seconds, 2),
                "total": round(total, 2),
            },
        }

    if mode in ("b", "compare"):
        try:
            # B 전용 사전 STT는 whisper-1 대신 더 빠른 gpt-4o-transcribe를 쓴다
            # (실측 0.9s vs 1.45s) — 이 텍스트는 RAG 검색 쿼리로만 쓰이고 화면에 보여주는
            # 정확한 전사가 필요한 게 아니라서, 정확도보다 속도를 우선해도 된다.
            fast_config = dataclasses.replace(state["config"], stt_model="gpt-4o-transcribe")
            pre_stt = transcribe(state["client"], fast_config, audio_bytes, filename=f"answer.{ext}")
            if result["stt_text"] is None:
                result["stt_text"] = pre_stt.text

            pcm_bytes = _to_pcm16_24k_mono(audio_bytes)
            b_result = run_realtime_turn(
                client=state["client"],
                config=state["config"],
                rag=state["rag"],
                retrieval_query=pre_stt.text,
                user_audio_pcm16_24k=pcm_bytes,
                juror_key=juror_key,
            )
            result["pipeline_b"] = {
                "followup_question": b_result.response_text or None,
                "citation": b_result.citation,
                "audio_base64": _pcm16_to_wav_b64(b_result.audio_pcm16_24k),
                "latencies": {
                    "pre_stt": round(pre_stt.seconds, 2),
                    "first_audio": round(b_result.commit_to_first_audio_seconds, 2)
                    if b_result.commit_to_first_audio_seconds is not None
                    else None,
                    "done": round(b_result.commit_to_done_seconds, 2),
                },
            }
        except subprocess.CalledProcessError:
            result["pipeline_b"] = {"error": "오디오 변환(ffmpeg) 실패"}
        except Exception as e:  # Realtime 세션 에러는 B 패널만 비우고 나머지는 계속 진행
            result["pipeline_b"] = {"error": str(e)}

    return JSONResponse(result)
