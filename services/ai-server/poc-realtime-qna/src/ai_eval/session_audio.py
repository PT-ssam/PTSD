"""WS 오디오 계층 (J-03): `interfaces.SessionTransport` 구현 + `/internal/ws/sessions` WebSocket 경로.

BE(SessionWebSocketHandler)가 FE↔AI 사이를 그대로 중계한다. 연결되면 BE가 `session.start`를 먼저 보내고, 그 뒤로는
JSON 텍스트와 바이너리 음성 프레임을 주고받는다.

  입력  FE → AI  바이너리: 16 kHz · 모노 · PCM s16le, 20 ms = 640 B 프레임
                 텍스트:   session.start (그 밖의 텍스트는 무시하고 로그만 남긴다)
  출력  AI → FE  텍스트:   question.ask · turn.end (이 모듈) / judgment.update · followup.added · session.ended 등
                            (턴 로직이 send_event로 보내는 것)
                 바이너리: 질문 TTS, 24 kHz · 모노 · PCM s16le. question.ask 바로 뒤에 보낸다.
                            question.ask.data.audio = {utteranceId, durationMs} (TTS가 없으면 null = 글자만)

턴 하나의 흐름
  question.ask 송출(+TTS) → 듣기 시작 → Silero VAD로 말 시작·끝 감지 → 무음이 PTSSAM_VAD_SILENCE_MS 이어지면
  Smart Turn이 "말이 끝났나" 판단 → 끝났으면 turn.end(VAD) → SenseVoice 전사 → TurnHandler.on_turn_end(...)
  · 질문 뒤 말이 없으면 NO_SPEECH(SessionContext.no_speech_timeout_sec, 기본 15초)
  · 답변이 PTSSAM_MAX_ANSWER_SEC를 넘으면 MAX_ANSWER
  · TTS 송출 중에는 듣지 않는다(끼어들기 없음)

계약 v1.1 JSON에 없는 이벤트(session.ready · transcript.partial · tts.start/end · answer.finish · 오디오 오류 코드)는
02 문서 6.2 확인 전까지 보내거나 받지 않는다. 잘못된 프레임은 버리고 로그만 남긴다.

환경 변수
  PTSSAM_VAD_SILENCE_MS      Smart Turn 판단을 부르는 무음 길이(기본 600)
  PTSSAM_MAX_ANSWER_SEC      답변 최대 길이(기본 120)
  PTSSAM_NO_SPEECH_SEC       무응답 제한 덮어쓰기(초, 기본은 session.start limits.noSpeechTimeoutSec)
  PTSSAM_SMART_TURN_THRESHOLD  Smart Turn p(complete) 기준(기본 0.5)
  PTSSAM_TTS                 off면 TTS 없이 글자만(audio=null)
  PTSSAM_TTS_MODEL / PTSSAM_TTS_VOICE   OpenAI TTS 모델·기본 목소리(기본 gpt-4o-mini-tts / marin)
  PTSSAM_VOICE_MODELS_DIR    음성 모델 폴더(기본 poc-realtime-qna/models/voice, 클러스터는 EFS voice-models)
  PTSSAM_WS_TOKEN            있으면 WS 핸드셰이크에 `Authorization: Bearer <값>` 필요(BE가 아직 안 보내서 기본 없음)
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import subprocess
import sys
import threading
import time
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from . import be_contract
from .interfaces import OutgoingQuestion, SessionContext

logger = logging.getLogger('ptssam.session_audio')
metrics_logger = logging.getLogger('ptssam.turn_metrics')

IN_RATE, OUT_RATE = 16000, 24000
FRAME_BYTES = 640                      # 20 ms @ 16 kHz s16le
FRAME_MS = 20
OUT_CHUNK_BYTES = 4800                 # 100 ms @ 24 kHz s16le
PRE_ROLL_FRAMES = 10                   # 말 시작 앞 200 ms도 전사에 넣는다


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def _epoch_ms() -> int:
    return int(time.time() * 1000)


@dataclass
class AudioSettings:
    silence_ms: int = 600
    max_answer_sec: float = 120.0
    no_speech_sec: float | None = None          # None → SessionContext.no_speech_timeout_sec
    smart_turn_threshold: float = 0.5
    watchdog_sec: float = 0.1

    @classmethod
    def from_env(cls) -> 'AudioSettings':
        raw = os.environ.get('PTSSAM_NO_SPEECH_SEC', '').strip()
        return cls(silence_ms=int(_env_float('PTSSAM_VAD_SILENCE_MS', 600)),
                   max_answer_sec=_env_float('PTSSAM_MAX_ANSWER_SEC', 120.0),
                   no_speech_sec=float(raw) if raw else None,
                   smart_turn_threshold=_env_float('PTSSAM_SMART_TURN_THRESHOLD', 0.5))


# ---------------------------------------------------------------- 음성 엔진 (테스트에서 가짜로 바꿔 끼운다)

@dataclass
class AudioEngines:
    vad_factory: Callable[[], Callable[[bytes], bool]]        # 세션마다 새 VAD(상태 있음): frame → 말하는 중?
    transcribe: Callable[[bytes], str]                        # 16 kHz PCM s16le → 글자
    turn_probability: Callable[[bytes], float]                # 16 kHz PCM s16le → p(말이 끝남)
    synthesize: Callable[[str, str | None], bytes | None] | None = None   # (글자, 목소리) → 24 kHz PCM s16le


def voice_models_dir() -> Path:
    raw = os.environ.get('PTSSAM_VOICE_MODELS_DIR', '').strip()
    return Path(raw).expanduser() if raw else Path(__file__).resolve().parents[2] / 'models' / 'voice'


def _pcm16_to_float(pcm: bytes):
    import numpy as np
    return np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0


def _wav_bytes(pcm: bytes, rate: int = IN_RATE) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, 'wb') as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(pcm)
    return buffer.getvalue()


def silero_vad_factory() -> Callable[[], Callable[[bytes], bool]]:
    """sherpa-onnx의 Silero VAD. 모델: <voice>/silero_vad.onnx."""
    import sherpa_onnx
    model = voice_models_dir() / 'silero_vad.onnx'
    if not model.is_file():
        raise FileNotFoundError(f'Silero VAD model not found: {model}')

    def make():
        config = sherpa_onnx.VadModelConfig()
        config.silero_vad.model = str(model)
        config.silero_vad.threshold = 0.5
        config.silero_vad.min_silence_duration = 0.1
        config.silero_vad.min_speech_duration = 0.1
        config.sample_rate = IN_RATE
        config.num_threads = 1
        detector = sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=30)

        def is_speech(frame: bytes) -> bool:
            detector.accept_waveform(_pcm16_to_float(frame))
            while not detector.empty():      # 완성된 구간은 버린다(전사는 이 모듈이 따로 모은 버퍼로 한다)
                detector.pop()
            return bool(detector.is_speech_detected())
        return is_speech
    return make


_sensevoice_lock = threading.Lock()
_sensevoice: Any = None


def sensevoice_transcribe(pcm: bytes) -> str:
    """SenseVoice int8(sherpa-onnx). 모델: <voice>/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17/."""
    global _sensevoice
    import sherpa_onnx
    with _sensevoice_lock:
        if _sensevoice is None:
            folder = voice_models_dir() / 'sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17'
            _sensevoice = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=str(folder / 'model.int8.onnx'), tokens=str(folder / 'tokens.txt'), num_threads=4,
                sample_rate=IN_RATE, feature_dim=80, provider='cpu', language='ko', use_itn=True)
        stream = _sensevoice.create_stream()
        stream.accept_waveform(IN_RATE, _pcm16_to_float(pcm))
        _sensevoice.decode_stream(stream)
        result = stream.result
    return (result if isinstance(result, str) else result.text).strip()


def smart_turn_probability(pcm: bytes) -> float:
    """Smart Turn v3.2(별도 프로세스, web_demo와 같은 방식). 모델: <voice>/smart-turn/smart-turn-v3.2-cpu.onnx."""
    worker = Path(__file__).resolve().parents[1] / 'smart_turn_worker.py'
    model = voice_models_dir() / 'smart-turn' / 'smart-turn-v3.2-cpu.onnx'
    proc = subprocess.run([sys.executable, str(worker), str(model)], input=_wav_bytes(pcm),
                          capture_output=True, check=True, timeout=30)
    return float(json.loads(proc.stdout.decode('utf-8'))['probability'])


def openai_tts(text: str, voice: str | None) -> bytes | None:
    """OpenAI TTS → 24 kHz PCM s16le(response_format=pcm). 실제 API 호출(비용 발생)."""
    from openai import OpenAI
    response = OpenAI().audio.speech.create(
        model=os.environ.get('PTSSAM_TTS_MODEL', 'gpt-4o-mini-tts'),
        voice=voice or os.environ.get('PTSSAM_TTS_VOICE', 'marin'), input=text, response_format='pcm')
    return response.read()


def default_engines() -> AudioEngines:
    tts_on = os.environ.get('PTSSAM_TTS', 'on').strip().lower() not in {'off', '0', 'false'}
    return AudioEngines(vad_factory=silero_vad_factory(), transcribe=sensevoice_transcribe,
                        turn_probability=smart_turn_probability, synthesize=openai_tts if tts_on else None)


# ---------------------------------------------------------------- 턴 수집기 (동기 · 프레임 단위)

@dataclass
class TurnCollector:
    """한 턴의 프레임을 모으고 '판단할 때'를 알려준다. 시간은 프레임 수로 센다(20 ms씩)."""
    silence_ms: int
    max_answer_ms: int
    turn_id: str | None = None
    speech_started: bool = False
    speech_ms: int = 0
    silence_run_ms: int = 0
    checked_this_silence: bool = False
    speech_end_ms: int | None = None
    pre_roll: list[bytes] = field(default_factory=list)
    audio: bytearray = field(default_factory=bytearray)

    def start(self, turn_id: str) -> None:
        self.turn_id, self.speech_started, self.speech_ms, self.silence_run_ms = turn_id, False, 0, 0
        self.checked_this_silence, self.speech_end_ms = False, None
        self.pre_roll, self.audio = [], bytearray()

    def feed(self, frame: bytes, speech: bool) -> str | None:
        """Returns 'CHECK'(Smart Turn 판단할 때) · 'MAX_ANSWER' · None."""
        if not self.speech_started:
            if not speech:
                self.pre_roll = (self.pre_roll + [frame])[-PRE_ROLL_FRAMES:]
                return None
            self.speech_started = True
            self.audio.extend(b''.join(self.pre_roll))
            self.pre_roll = []
        self.audio.extend(frame)
        if speech:
            self.speech_ms += FRAME_MS
            self.silence_run_ms, self.checked_this_silence = 0, False
            self.speech_end_ms = _epoch_ms()
            if self.speech_ms >= self.max_answer_ms:
                return 'MAX_ANSWER'
            return None
        self.silence_run_ms += FRAME_MS
        if self.silence_run_ms >= self.silence_ms and not self.checked_this_silence:
            self.checked_this_silence = True
            return 'CHECK'
        return None

    def reopen_silence(self) -> None:
        """Smart Turn이 '아직 말하는 중'이라고 했으면 무음을 다시 센다."""
        self.silence_run_ms, self.checked_this_silence = 0, False


# ---------------------------------------------------------------- 세션

class WsSessionTransport:
    """interfaces.SessionTransport 구현. 봉투(v·seq·ts)를 붙이고, 질문은 글자 + TTS 바이너리로 보낸다."""

    def __init__(self, session: 'AudioSession'):
        self.session = session

    async def send_question(self, question: OutgoingQuestion, audio_ref: str | None) -> None:
        await self.session.send_question(question)

    async def send_event(self, type_: str, data: dict) -> None:
        await self.session.send_json(type_, data)
        if type_ == 'session.ended':
            self.session.ended = True


class AudioSession:
    """WS 연결 하나. 수신 루프는 handle_text / handle_audio만 부르고, 무거운 일(TTS·STT·턴 로직)은 태스크에서 한다."""

    def __init__(self, send_text: Callable[[str], Awaitable[None]], send_bytes: Callable[[bytes], Awaitable[None]],
                 *, handler_factory: Callable[[Any], Any], engines: AudioEngines,
                 settings: AudioSettings | None = None):
        self._send_text, self._send_bytes = send_text, send_bytes
        self.handler_factory, self.engines = handler_factory, engines
        self.settings = settings or AudioSettings.from_env()
        self.transport = WsSessionTransport(self)
        self.handler: Any = None
        self.ctx: SessionContext | None = None
        self.voices: dict[str, str | None] = {}
        self.ended = False
        self.closed = False
        self.invalid_frames = 0
        self._seq = 0
        self._send_lock = asyncio.Lock()
        self._vad = None
        self._collector = TurnCollector(self.settings.silence_ms, int(self.settings.max_answer_sec * 1000))
        self._listening: str | None = None          # 지금 듣는 turn_id
        self._listen_since = 0.0
        self._utterances = 0
        self._metrics: dict[str, dict] = {}
        self._tasks: set[asyncio.Task] = set()
        self._watchdog: asyncio.Task | None = None

    # ------------------------------------------------------------ 보내기

    async def send_json(self, type_: str, data: dict) -> None:
        if self.closed:
            return
        async with self._send_lock:
            self._seq += 1
            try:
                await self._send_text(json.dumps(be_contract.envelope(type_, data, self._seq), ensure_ascii=False))
            except Exception:
                logger.info('send failed (%s); connection closed', type_)
                self.closed = True

    async def send_question(self, question: OutgoingQuestion) -> None:
        self._listening = None                     # 질문을 말하는 동안은 듣지 않는다
        started = time.perf_counter()
        pcm = None
        if self.engines.synthesize is not None:
            voice = self.voices.get(str(question.persona_id))
            try:
                pcm = await asyncio.to_thread(self.engines.synthesize, question.text, voice)
            except Exception:
                logger.warning('TTS failed for turn %s; sending text only', question.turn_id, exc_info=True)
        audio = None
        if pcm:
            self._utterances += 1
            audio = {'utteranceId': f'{question.turn_id}-u{self._utterances}', 'durationMs': len(pcm) * 1000 // (OUT_RATE * 2)}
        metrics = self._metrics.setdefault(question.turn_id, {})
        async with self._send_lock:
            if self.closed:
                return
            self._seq += 1
            try:
                await self._send_text(json.dumps(be_contract.envelope('question.ask', question.data(audio), self._seq),
                                                 ensure_ascii=False))
                metrics['ws_sent_ts'] = _epoch_ms()
                for offset in range(0, len(pcm or b''), OUT_CHUNK_BYTES):
                    await self._send_bytes(pcm[offset:offset + OUT_CHUNK_BYTES])
                    if offset == 0:
                        metrics['tts_first_byte_ms'] = round((time.perf_counter() - started) * 1000)
            except Exception:
                logger.info('send failed (question.ask); connection closed')
                self.closed = True
                return
        self._start_listening(question.turn_id)

    # ------------------------------------------------------------ 받기

    async def handle_text(self, raw: str) -> None:
        try:
            message = json.loads(raw)
        except ValueError:
            logger.warning('ignored non-JSON text message')
            return
        kind = message.get('type') if isinstance(message, dict) else None
        if kind != 'session.start':
            logger.info('ignored text message type=%r (not in contract v1.1)', kind)
            return
        if self.handler is not None:
            logger.warning('duplicate session.start ignored')
            return
        errors = be_contract.validate('sessionStartMessage', message)
        if errors:
            logger.warning('invalid session.start: %s', errors)
            await self._fail()
            return
        self.ctx = SessionContext.from_message(message['data'])
        self._vad = self.engines.vad_factory()
        self.handler = self.handler_factory(self.transport)
        self._watchdog = asyncio.create_task(self._watch())
        self._spawn(self._start_session())

    async def handle_audio(self, frame: bytes) -> None:
        if len(frame) != FRAME_BYTES:
            self.invalid_frames += 1
            if self.invalid_frames in (1, 10, 100) or self.invalid_frames % 1000 == 0:
                logger.warning('dropped audio frame of %d bytes (expected %d); %d so far',
                               len(frame), FRAME_BYTES, self.invalid_frames)
            return
        turn_id = self._listening
        if turn_id is None or self._vad is None:
            return
        event = self._collector.feed(frame, bool(self._vad(frame)))
        if event == 'MAX_ANSWER':
            self._end_turn(turn_id, 'MAX_ANSWER')
        elif event == 'CHECK':
            self._spawn(self._check_turn(turn_id, bytes(self._collector.audio)))

    async def close(self) -> None:
        """연결이 끊김(사용자 종료 · BE 종료)."""
        if self._watchdog:
            self._watchdog.cancel()
        self._listening = None
        if self.handler is not None and not self.ended:
            end = getattr(self.handler, 'on_session_end', None)
            if end is not None:
                try:
                    await end('USER')
                except Exception:
                    logger.exception('on_session_end failed')
        self.closed = True
        await self.drain()

    async def drain(self) -> None:
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    # ------------------------------------------------------------ 내부

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _start_session(self) -> None:
        try:
            ready = await self.handler.on_session_start(self.ctx)
        except Exception:
            logger.exception('session %s: on_session_start failed', self.ctx.session_id if self.ctx else '-')
            await self._fail()
            return
        for persona in (ready or {}).get('personas') or []:   # session.ready는 아직 보내지 않는다(02 6.2 확인 전)
            self.voices[str(persona.get('personaId'))] = persona.get('voice')

    async def _fail(self) -> None:
        if not self.ended:
            self.ended = True
            await self.send_json('session.ended', {'reason': 'ERROR', 'completedTurns': 0, 'mainAsked': 0,
                                                   'followupsAsked': 0})

    def _start_listening(self, turn_id: str) -> None:
        if self.ended or self.closed:
            return
        self._collector.start(turn_id)
        self._listen_since = time.monotonic()
        self._listening = turn_id

    def _no_speech_sec(self) -> float:
        if self.settings.no_speech_sec is not None:
            return self.settings.no_speech_sec
        return float(self.ctx.no_speech_timeout_sec if self.ctx else 15)

    async def _watch(self) -> None:
        while True:
            await asyncio.sleep(self.settings.watchdog_sec)
            turn_id = self._listening
            if (turn_id is not None and not self._collector.speech_started
                    and time.monotonic() - self._listen_since >= self._no_speech_sec()):
                self._end_turn(turn_id, 'NO_SPEECH')

    async def _check_turn(self, turn_id: str, audio: bytes) -> None:
        try:
            probability = await asyncio.to_thread(self.engines.turn_probability, audio)
        except Exception:
            logger.warning('Smart Turn failed; treating silence as end of turn', exc_info=True)
            probability = 1.0
        if self._listening != turn_id:
            return
        self._metrics.setdefault(turn_id, {})['smart_turn_ts'] = _epoch_ms()
        if probability >= self.settings.smart_turn_threshold:
            self._end_turn(turn_id, 'VAD', audio)       # 판단한 그 오디오를 전사한다(판단 중 들어온 무음 제외)
        else:
            self._collector.reopen_silence()

    def _end_turn(self, turn_id: str, reason: str, audio: bytes | None = None) -> None:
        if self._listening != turn_id:
            return
        self._listening = None                     # 이 턴의 프레임은 더 받지 않는다
        if audio is None:
            audio = bytes(self._collector.audio) if self._collector.speech_started else b''
        speech_end = self._collector.speech_end_ms if reason != 'NO_SPEECH' else None
        self._spawn(self._finish_turn(turn_id, reason, audio, speech_end))

    async def _finish_turn(self, turn_id: str, reason: str, audio: bytes, speech_end_ms: int | None) -> None:
        await self.send_json('turn.end', {'turnId': turn_id, 'reason': reason, 'speechEndMs': speech_end_ms})
        metrics = self._metrics.setdefault(turn_id, {})
        metrics.update(reason=reason, speech_end=speech_end_ms, turn_end_sent_ts=_epoch_ms())
        transcript = ''
        if audio and reason != 'NO_SPEECH':
            started = time.perf_counter()
            try:
                transcript = await asyncio.to_thread(self.engines.transcribe, audio)
            except Exception:
                logger.warning('STT failed for turn %s; passing empty transcript', turn_id, exc_info=True)
            metrics['stt_ms'] = round((time.perf_counter() - started) * 1000)
        try:
            await self.handler.on_turn_end(turn_id, transcript, reason, speech_end_ms)
        except Exception:
            logger.exception('on_turn_end failed for turn %s', turn_id)
        metrics_logger.info(json.dumps({'sessionId': self.ctx.session_id if self.ctx else None, 'turnId': turn_id,
                                        **self._metrics.pop(turn_id, metrics)}, ensure_ascii=False))


# ---------------------------------------------------------------- FastAPI 경로

def _default_handler_factory(transport):
    from .session_turns import TurnLogic
    return TurnLogic(transport)


def create_router(*, handler_factory: Callable[[Any], Any] | None = None,
                  engines_factory: Callable[[], AudioEngines] | None = None):
    router = APIRouter()

    @router.websocket('/internal/ws/sessions')
    async def ws_sessions(websocket: WebSocket):
        token = os.environ.get('PTSSAM_WS_TOKEN', '').strip()
        if token and websocket.headers.get('authorization', '') != f'Bearer {token}':
            await websocket.close(code=1008)
            return
        await websocket.accept()
        try:
            engines = (engines_factory or default_engines)()
        except Exception:
            logger.exception('voice engines unavailable')
            await websocket.close(code=1011)
            return
        session = AudioSession(websocket.send_text, websocket.send_bytes,
                               handler_factory=handler_factory or _default_handler_factory, engines=engines)
        try:
            while True:
                message = await websocket.receive()
                if message.get('type') == 'websocket.disconnect':
                    break
                if message.get('bytes') is not None:
                    await session.handle_audio(message['bytes'])
                elif message.get('text') is not None:
                    await session.handle_text(message['text'])
        except WebSocketDisconnect:
            pass
        finally:
            await session.close()
    return router


router = create_router()
