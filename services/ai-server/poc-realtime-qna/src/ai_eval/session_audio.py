"""WS 오디오 계층 (J-03): `/internal/ws/sessions` + `interfaces.SessionTransport` 구현. 임시 텍스트 모드(#58 ws_sessions)를 대체한다.

BE(SessionWebSocketHandler)가 `Authorization: Bearer ${DOCUMENT_JOB_DISPATCH_TOKEN}`으로 접속해 `session.start`를 먼저
보내고, 그 뒤로는 FE↔AI의 JSON 텍스트와 바이너리 음성 프레임을 그대로 중계한다.

받는 메시지
  바이너리      16 kHz · 모노 · PCM s16le, 20 ms = 640 B 프레임(그 밖의 크기는 버린다)
  session.start  {sessionId, projectId?, mode?, roundNo?, personaSetId?, participantPersonaIds?, limits?}
  session.end    {}                     → TurnLogic.on_session_end('USER') → session.ended{reason: USER}
                                          (BE가 이걸 받아 회차를 끝내고 평가 작업을 등록한다)
  answer.finish  {turnId}               → turn.end{reason: MANUAL} 후 그때까지의 음성을 전사해 넘긴다
  answer.text    {turnId, transcript, reason?}  개발용: 음성 대신 글로 답한다(STT 없이 on_turn_end)
  session.pause / session.resume        턴 로직에 체크포인트 저장·복원이 생기기 전까지 지원하지 않는다(error)
  calibration.skip {}                   마이크 보정 중 발화 단계를 건너뛴다(그때까지 잰 값으로 맞춤)
보내는 메시지
  session.ready → question.ask(+TTS 바이너리, 24 kHz PCM s16le) → turn.end → (턴 로직) judgment.update ·
  followup.added · session.notice · session.ended / error {code, fatal, message, turnId?}
  봉투는 {v:1, type, ts, seq, data}. 첫 question.ask는 session.ready 뒤에 나간다.

마이크 보정(PTSSAM_MIC_CALIBRATION=on 또는 session.start {calibration: true}, mic_calibration.py)
  session.start 처리 뒤, session.ready 전에:
  calibration.prompt {stage: ambient, durationMs, message}  → 2초 소음 측정
  calibration.prompt {stage: speech, timeoutMs, message}    → "말해 보세요"(말 1.5초 또는 8초 제한)
  calibration.result {noiseDb, speechDb, snrDb, gateDb, pitchHz, pitchRangeHz, speechMs, quality, message}
  그 뒤 회차 동안 말 판정 = VAD ∧ 크기 ≥ gateDb (+ SNR 낮으면 말 시작 때 피치 범위 확인).
  FE 가 보정 화면을 그리지 않아도 시간 제한으로 끝나므로 회차는 멈추지 않는다.

턴 하나의 흐름
  question.ask 송출(+TTS) → 듣기 시작 → Silero VAD로 말 시작·끝 감지 → 무음이 PTSSAM_VAD_SILENCE_MS 이어지면
  "말이 끝났나" 판단 → 끝났으면 turn.end(VAD) → 전사 → TurnHandler.on_turn_end(...)
  · 판단 모델(turn_model): namo = 실시간 전사(①) 글자를 Namo 가 본다(모델 파일이 있고 스트리밍 전사가 열린 턴).
    무음 동안 글자가 바뀔 때마다 다시 보고, 계속 "아직"이어도 무음이 PTSSAM_TURN_FALLBACK_MS 이어지면 끝낸다.
    smart-turn = 그때까지의 음성을 Smart Turn 이 본다("아직"이면 다음 무음에서 다시). Namo 를 못 쓸 때 쓴다.
  · 질문 뒤 말이 없으면 NO_SPEECH(SessionContext.no_speech_timeout_sec, 기본 15초)
  · 답변이 PTSSAM_MAX_ANSWER_SEC를 넘으면 MAX_ANSWER
  · TTS 송출 중에는 듣지 않는다(끼어들기 없음)

STT 두 갈래(12/01, deepgram_stt 모듈 설명)
  ① 실시간: 턴마다 Deepgram 스트리밍(+ 턴 로직이 세션 시작 때 읽은 제안 용어 keyterm, handler.stt_keyterms) → transcript.
     판단(luna)은 이것만 쓴다.
  ② 보고서용: 턴이 끝나면 그 턴의 PCM 을 on_turn_end(audio=, stt=)로 넘긴다. 턴 로직(rounds 'stt' 작업)이 WAV 로 저장하고
     Deepgram REST 로 다시 전사한다. 끼어들기로 끊긴 턴도 on_turn_interrupted(audio=)로 넘긴다(그것도 대답).
     ② 음성은 ①(스트리밍)에 보낸 것과 같은 프레임 전부다(듣기 시작 ~ 턴 종료, _answer_audio). VAD 가 말 시작을 늦게 잡거나
     짧은 소리를 잡음으로 지워도(TurnCollector.audio) ② 는 잘리지 않는다. 턴 종료 판단은 예전처럼 TurnCollector 가 한다.
     상한: (PTSSAM_MAX_ANSWER_SEC × 2 + 60)초. 넘으면 앞쪽(대개 말하기 전 무음)부터 버린다.
     이 인자 · 훅을 받지 않는 예전 턴 로직에는 넘기지 않는다.

환경 변수
  DOCUMENT_JOB_DISPATCH_TOKEN  WS 핸드셰이크 Bearer(없으면 PTSSAM_INTERNAL_TOKEN). 둘 다 없으면
                               PTSSAM_WS_ALLOW_NO_TOKEN=on(로컬)일 때만 접속을 받는다
  PTSSAM_VAD_SILENCE_MS      턴 끝 판단을 시작하는 무음 길이(기본 1200)
  PTSSAM_TURN_MODEL          namo | smart-turn(비우면 <voice>/namo-korean 모델이 있을 때 namo, namo_turn.py)
  PTSSAM_NAMO_THRESHOLD      Namo p(말이 끝남) 기준(기본 0.5)
  PTSSAM_TURN_FALLBACK_MS    Namo 가 "아직"이라고 해도 무음이 이만큼 이어지면 끝낸다(기본 5000)
  PTSSAM_MIC_CALIBRATION     on 이면 모든 세션 시작 때 마이크 보정(기본 off; session.start calibration:true 로도 켬)
  PTSSAM_MAX_ANSWER_SEC      답변 최대 길이(기본 120)
  PTSSAM_NO_SPEECH_SEC       무응답 제한 덮어쓰기(초, 기본은 session.start limits.noSpeechTimeoutSec)
  PTSSAM_SMART_TURN_THRESHOLD  Smart Turn p(complete) 기준(기본 0.65)
  PTSSAM_SESSION_STT         deepgram(DEEPGRAM_API_KEY 가 있으면 기본) | sensevoice. deepgram 은 턴마다 스트리밍 전사하고,
                               실패하면 턴 전체를 REST → SenseVoice 순으로 다시 전사한다(설정은 deepgram_stt.py)
  PTSSAM_INTERRUPTIONS       on(기본)|off. 답변 중 다른 위원 끼어들기(PTSSAM_INTERRUPT_CHECK_SEC마다 턴 로직에 묻는다)
  PTSSAM_TTS                 off면 TTS 없이 글자만(audio=null)
  PTSSAM_TTS_PROVIDER        elevenlabs 면 감정 태그 TTS 먼저(ELEVENLABS_EMOTION_MODEL=eleven_v4_turbo), 실패하거나 키가 없으면
                               OpenAI TTS 에 같은 감정을 말투 지시(instructions)로 넣는다(master_director.tts_instructions)
  PTSSAM_TTS_MODEL / PTSSAM_TTS_VOICE   OpenAI TTS 모델·기본 목소리(기본 gpt-4o-mini-tts / marin)
  PTSSAM_VOICE_MODELS_DIR    음성 모델 폴더(기본 poc-realtime-qna/models/voice, 클러스터는 EFS voice-models)
"""
from __future__ import annotations

import asyncio
import hmac
import inspect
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

from . import be_contract, mic_calibration
from .interfaces import OutgoingQuestion, SessionContext

logger = logging.getLogger('ptssam.session_audio')
metrics_logger = logging.getLogger('ptssam.turn_metrics')

IN_RATE, OUT_RATE = 16000, 24000
FRAME_BYTES = 640                      # 20 ms @ 16 kHz s16le
FRAME_MS = 20
OUT_CHUNK_BYTES = 4800                 # 100 ms @ 24 kHz s16le
PRE_ROLL_FRAMES = 50                   # 말 시작 앞 1초도 전사에 넣는다(턴 판단 · 대체 전사용 VAD 버퍼)
BYTES_PER_SEC = 32000                  # 16 kHz · s16le · 모노


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def _epoch_ms() -> int:
    return int(time.time() * 1000)


@dataclass
class AudioSettings:
    silence_ms: int = 1200
    min_speech_ms: int = 240
    max_answer_sec: float = 120.0
    no_speech_sec: float | None = None          # None → SessionContext.no_speech_timeout_sec
    smart_turn_threshold: float = 0.65
    namo_threshold: float = 0.5
    turn_fallback_ms: int = 5000                # Namo "아직"이 이어질 때 턴을 끝내는 무음 길이
    watchdog_sec: float = 0.1
    calibration: bool = False                   # 모든 세션 시작 때 마이크 보정

    @classmethod
    def from_env(cls) -> 'AudioSettings':
        raw = os.environ.get('PTSSAM_NO_SPEECH_SEC', '').strip()
        return cls(silence_ms=int(_env_float('PTSSAM_VAD_SILENCE_MS', 1200)),
                   min_speech_ms=int(_env_float('PTSSAM_VAD_MIN_SPEECH_MS', 240)),
                   max_answer_sec=_env_float('PTSSAM_MAX_ANSWER_SEC', 120.0),
                   no_speech_sec=float(raw) if raw else None,
                   smart_turn_threshold=_env_float('PTSSAM_SMART_TURN_THRESHOLD', 0.65),
                   namo_threshold=_env_float('PTSSAM_NAMO_THRESHOLD', 0.5),
                   turn_fallback_ms=int(_env_float('PTSSAM_TURN_FALLBACK_MS', 5000)),
                   calibration=os.environ.get('PTSSAM_MIC_CALIBRATION', '').strip().lower() in ('1', 'on', 'true', 'yes'))


# ---------------------------------------------------------------- 음성 엔진 (테스트에서 가짜로 바꿔 끼운다)

@dataclass
class AudioEngines:
    vad_factory: Callable[[], Callable[[bytes], bool]]        # 세션마다 새 VAD(상태 있음): frame → 말하는 중?
    transcribe: Callable[[bytes], str]                        # 16 kHz PCM s16le → 글자
    turn_probability: Callable[[bytes], float]                # 16 kHz PCM s16le → p(말이 끝남)
    synthesize: Callable[[str, str | None], bytes | None] | None = None   # (글자, 목소리) → 24 kHz PCM s16le
    # 턴마다 여는 스트리밍 전사(on_partial) → send(pcm) · await finish() → 최종 글자 · await aclose().
    # 있으면 턴 종료 때 finish() 결과를 쓰고, 실패하면 transcribe(턴 전체 PCM)로 다시 전사한다.
    stream_factory: Callable[[Callable[[str], Awaitable[None]] | None], Any] | None = None
    # (글자, 목소리, 연출) → 24 kHz PCM. 있으면 먼저 쓰고, 실패하면 synthesize로 대체한다(PTSSAM_TTS_PROVIDER=elevenlabs)
    synthesize_directed: Callable[[str, str | None, dict | None], bytes | None] | None = None
    # 실시간 전사 글자 → p(말이 끝남)(Namo). 있으면 스트리밍 전사가 열린 턴은 이걸로 판단하고, 아니면 turn_probability(음성).
    text_turn_probability: Callable[[str], float] | None = None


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


def openai_tts(text: str, voice: str | None, instructions: str | None = None) -> bytes | None:
    """OpenAI TTS → 24 kHz PCM s16le(response_format=pcm). 실제 API 호출(비용 발생).
    instructions: 말투 지시(gpt-4o-mini-tts 만 받는다. tts-1 계열이면 보내지 않는다)."""
    from openai import OpenAI
    from ..voice_casting import openai_voice
    model = os.environ.get('PTSSAM_TTS_MODEL', 'gpt-4o-mini-tts')
    extra = {'instructions': instructions} if instructions and 'gpt-4o' in model else {}
    voice = openai_voice(voice)            # 한국어 ElevenLabs 목소리 키면 같은 성별 OpenAI 목소리로
    response = OpenAI().audio.speech.create(
        model=model, voice=voice or os.environ.get('PTSSAM_TTS_VOICE', 'marin'), input=text, response_format='pcm',
        **extra)
    return response.read()


def openai_tts_directed(text: str, voice: str | None, delivery: dict | None) -> bytes | None:
    """마스터 오케스트레이터 연출(mood · speed)을 OpenAI TTS 말투 지시로 바꿔 합성한다."""
    from .master_director import tts_instructions
    return openai_tts(text, voice, tts_instructions(delivery))


def chain_directed(*engines):
    """연출 TTS 를 순서대로 시도한다(ElevenLabs → OpenAI 말투 지시). 하나가 실패하면 다음 것을 쓴다."""
    def synthesize(text: str, voice: str | None, delivery: dict | None) -> bytes | None:
        last: Exception | None = None
        for engine in engines:
            try:
                pcm = engine(text, voice, delivery)
                if pcm:
                    return pcm
            except Exception as exc:
                last = exc
                logger.warning('directed TTS %s failed (%s); trying next', getattr(engine, '__name__', engine),
                               type(exc).__name__)
        if last is not None:
            raise last
        return None
    return synthesize


def _accepts(fn: Any, name: str) -> bool:
    """fn 이 키워드 인자 name 을 받는가(예전 구현 · 테스트 가짜에는 새 인자를 넘기지 않는다)."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return name in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())


def interruptions_enabled() -> bool:
    """PTSSAM_INTERRUPTIONS: on(기본) | off. 켜져 있어도 판단 조건은 턴 로직이 정한다."""
    return os.environ.get('PTSSAM_INTERRUPTIONS', 'on').strip().lower() not in ('off', '0', 'false')


def session_stt() -> str:
    """PTSSAM_SESSION_STT: deepgram(DEEPGRAM_API_KEY 가 있으면 기본) | sensevoice."""
    from . import deepgram_stt
    raw = os.environ.get('PTSSAM_SESSION_STT', '').strip().lower()
    if raw in ('sensevoice', 'deepgram'):
        if raw == 'deepgram' and not deepgram_stt.configured():
            logger.warning('PTSSAM_SESSION_STT=deepgram but DEEPGRAM_API_KEY is empty; using SenseVoice')
            return 'sensevoice'
        return raw
    return 'deepgram' if deepgram_stt.configured() else 'sensevoice'


def turn_model() -> str:
    """PTSSAM_TURN_MODEL: namo | smart-turn. 비우면 Namo 모델 파일(<voice>/namo-korean)이 있을 때 namo."""
    from . import namo_turn
    raw = os.environ.get('PTSSAM_TURN_MODEL', '').strip().lower()
    if raw in ('smart-turn', 'smart_turn', 'smartturn'):
        return 'smart-turn'
    if namo_turn.available():
        return 'namo'
    if raw == 'namo':
        logger.warning('PTSSAM_TURN_MODEL=namo but the model is missing in %s; using Smart Turn', namo_turn.model_dir())
    return 'smart-turn'


def deepgram_transcribe(pcm: bytes, keyterms: list[str] | None = None) -> str:
    """턴 전체 REST 전사(스트림 실패 · 스트리밍 꺼짐). 그것도 실패하면 SenseVoice.
    keyterms: 세션의 제안 용어 keyterm(없으면 고정 용어만)."""
    from . import deepgram_stt
    try:
        return deepgram_stt.transcribe_pcm(pcm, deepgram_stt.select_keyterms() if keyterms is None else keyterms)
    except Exception as exc:
        logger.warning('deepgram REST failed (%s); falling back to SenseVoice', type(exc).__name__)
        return sensevoice_transcribe(pcm)


def elevenlabs_tts(text: str, voice: str | None, delivery: dict | None) -> bytes | None:
    """ElevenLabs 한국어 목소리 + 마스터 오케스트레이터 연출(감정 태그 · 속도 · 안정도) → 24 kHz PCM s16le.

    목소리: ELEVENLABS_VOICE_MAP(위원 키 → BE 목소리 이름 → default 순). 감정이 있는 발화는
    ELEVENLABS_EMOTION_MODEL(예: eleven_v4_turbo, 태그 지원), 중립은 ELEVENLABS_MODEL(코드 기본 flash, dev 는 v4 Turbo)."""
    from .. import elevenlabs_tts as el
    delivery = delivery or {}
    mood = delivery.get('mood') or None
    voice_id = el.voice_for(voice, delivery.get('judge_key'))
    model = el.model_for(mood if mood != 'neutral' else None)
    settings = {'stability': float(delivery.get('stability') or 0.5), 'similarity_boost': 0.75}
    if el.supports_speed(model):   # v4 계열은 speed 를 쓰지 않는다 → 빠르기 연출은 태그 · stability 로만
        settings['speed'] = max(0.7, min(1.2, float(delivery.get('speed') or 1.0)))
    return el.synthesize(text, voice_id=voice_id, model=model, mood=mood, output_format=f'pcm_{OUT_RATE}',
                         voice_settings=settings).audio


def default_engines() -> AudioEngines:
    tts_on = os.environ.get('PTSSAM_TTS', 'on').strip().lower() not in {'off', '0', 'false'}
    transcribe, stream_factory = sensevoice_transcribe, None
    if session_stt() == 'deepgram':
        from . import deepgram_stt
        transcribe = deepgram_transcribe
        stream_factory = deepgram_stt.open_stream if deepgram_stt.streaming_enabled() else None
    text_turn = None
    if stream_factory is not None and turn_model() == 'namo':     # Namo 는 실시간 전사 글자가 있어야 판단한다
        from . import namo_turn
        namo_turn.warm()                       # 첫 질문 TTS 가 나가는 동안 모델을 올려 둔다
        text_turn = namo_turn.probability
    directed = None
    if tts_on:
        # 우호도 · 압박 단계에 따른 감정 연출. ElevenLabs(감정 태그)를 먼저, 실패하거나 없으면 OpenAI 말투 지시로 낸다.
        engines = []
        if os.environ.get('PTSSAM_TTS_PROVIDER', 'openai').strip().lower() == 'elevenlabs':
            from .. import elevenlabs_tts as el
            if el.configured():
                engines.append(elevenlabs_tts)
            else:
                logger.warning('PTSSAM_TTS_PROVIDER=elevenlabs but no ElevenLabs key; using OpenAI TTS')
        engines.append(openai_tts_directed)
        directed = chain_directed(*engines)
    return AudioEngines(vad_factory=silero_vad_factory(), transcribe=transcribe,
                        turn_probability=smart_turn_probability, synthesize=openai_tts if tts_on else None,
                        synthesize_directed=directed, stream_factory=stream_factory,
                        text_turn_probability=text_turn)


# ---------------------------------------------------------------- 턴 수집기 (동기 · 프레임 단위)

@dataclass
class TurnCollector:
    """한 턴의 프레임을 모으고 '판단할 때'를 알려준다. 시간은 프레임 수로 센다(20 ms씩)."""
    silence_ms: int
    max_answer_ms: int
    min_speech_ms: int = 0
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
            if self.speech_ms < self.min_speech_ms:
                # 짧은 숨소리·클릭 잡음은 발화로 보지 않고 대기 상태로 되돌린다
                self.speech_started, self.speech_ms, self.silence_run_ms = False, 0, 0
                self.checked_this_silence, self.speech_end_ms = False, None
                self.audio.clear()
                return None
            self.checked_this_silence = True
            return 'CHECK'
        return None

    def reopen_silence(self) -> None:
        """Smart Turn이 '아직 말하는 중'이라고 했으면 무음을 다시 센다."""
        self.silence_run_ms, self.checked_this_silence = 0, False


# ---------------------------------------------------------------- 세션

WS_PATH = '/internal/ws/sessions'


def _expected_token() -> str:
    return (os.environ.get('DOCUMENT_JOB_DISPATCH_TOKEN') or os.environ.get('PTSSAM_INTERNAL_TOKEN') or '').strip()


def authorized(headers) -> bool:
    """Bearer = DOCUMENT_JOB_DISPATCH_TOKEN. 토큰이 설정되지 않았으면 PTSSAM_WS_ALLOW_NO_TOKEN=on(로컬)일 때만 허용."""
    expected = _expected_token()
    if not expected:
        return os.environ.get('PTSSAM_WS_ALLOW_NO_TOKEN', '').strip().lower() in ('1', 'on', 'true', 'yes')
    scheme, _, token = (headers.get('authorization') or '').partition(' ')
    return scheme.lower() == 'bearer' and hmac.compare_digest(token.strip().encode(), expected.encode())


class WsSessionTransport:
    """interfaces.SessionTransport 구현. 봉투(v·seq·ts)를 붙이고, 질문은 글자 + TTS 바이너리로 보낸다."""

    def __init__(self, session: 'AudioSession'):
        self.session = session

    async def send_question(self, question: OutgoingQuestion, audio_ref: str | None) -> None:
        await self.session.emit_question(question)

    async def send_event(self, type_: str, data: dict) -> None:
        await self.session.emit_event(type_, data)


class AudioSession:
    """WS 연결 하나. 수신 루프는 handle_text / handle_audio만 부르고, 무거운 일(TTS·STT·턴 로직)은 태스크에서 한다.

    session.ready가 나가기 전에 턴 로직이 보낸 것(첫 question.ask)은 모아 두었다가 ready 뒤에 순서대로 보낸다."""

    def __init__(self, send_text: Callable[[str], Awaitable[None]], send_bytes: Callable[[bytes], Awaitable[None]],
                 *, handler_factory: Callable[[Any], Any], engines: AudioEngines,
                 settings: AudioSettings | None = None, close: Callable[[], Awaitable[None]] | None = None):
        self._send_text, self._send_bytes, self._close_socket = send_text, send_bytes, close
        self.handler_factory, self.engines = handler_factory, engines
        self.settings = settings or AudioSettings.from_env()
        self.transport = WsSessionTransport(self)
        self.handler: Any = None
        self.ctx: SessionContext | None = None
        self.voices: dict[str, str | None] = {}
        self.started = False                       # session.ready를 보냈다
        self.ended = False                         # session.ended를 보냈다(또는 치명 오류)
        self.closed = False                        # 더 보낼 수 없다
        self.invalid_frames = 0
        self._held: list[tuple] | None = []        # ready 전에 쌓인 송신
        self._seq = 0
        self._send_lock = asyncio.Lock()
        self._vad = None
        self._calibrator: mic_calibration.Calibrator | None = None   # 보정 중
        self._calibrated = asyncio.Event()
        self._gate: mic_calibration.SpeechGate | None = None          # 보정 결과(없으면 VAD 그대로)
        self.calibration: mic_calibration.CalibrationResult | None = None
        self._collector = TurnCollector(self.settings.silence_ms, int(self.settings.max_answer_sec * 1000),
                                        min_speech_ms=self.settings.min_speech_ms)
        self._listening: str | None = None         # 지금 듣는 turn_id
        self._listen_since = 0.0
        self._utterances = 0
        self._metrics: dict[str, dict] = {}
        self._tasks: set[asyncio.Task] = set()
        self._watchdog: asyncio.Task | None = None
        self._stream: Any = None                   # 지금 턴의 스트리밍 전사(engines.stream_factory)
        self._stream_turn: str | None = None
        self.partial_text = ''                     # 지금 턴의 중간 전사(화면에 보내지 않는다. 끼어들기 · Namo 판단 등 내부용)
        self._text_check: dict[str, Any] = {}      # Namo: 마지막으로 본 (턴, 말 끝, 글자) · 판단 중인지
        self._pre_synthesized: dict[str, tuple[bytes | None, float, str | None]] = {}
        self._preparing_interruption: tuple[str, asyncio.Event] | None = None
        self._turn_end_events: dict[str, asyncio.Event] = {}               # turn.end 송신 완료 신호(끼어들기 경합 정렬)
        self._base_elapsed_sec = 0.0
        self._session_started_at: float | None = None
        # ② 보고서용 음성: 듣는 동안 받은 프레임 전부(스트리밍 ①과 같은 소리). VAD 와 무관하게 모은다.
        self._answer_audio = bytearray()
        self._answer_audio_turn: str | None = None
        cap = int((self.settings.max_answer_sec * 2 + 60) * BYTES_PER_SEC)
        self._answer_audio_cap = max(FRAME_BYTES, cap - cap % FRAME_BYTES)

    # ------------------------------------------------------------ 보내기

    async def emit_question(self, question: OutgoingQuestion) -> None:
        if self._held is not None:
            self._held.append(('question', question))
        else:
            await self._send_question(question)

    async def emit_event(self, type_: str, data: dict) -> None:
        if self._held is not None:
            self._held.append(('event', type_, data))
            return
        await self.send_json(type_, data)
        if type_ == 'session.ended':
            await self._mark_ended()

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

    async def send_error(self, code: str, message: str, *, fatal: bool, turn_id: str | None = None) -> None:
        data = {'code': code, 'fatal': fatal, 'message': message}
        if turn_id:
            data['turnId'] = turn_id
        await self.send_json('error', data)        # 오류는 ready 전이라도 바로 보낸다
        if fatal:
            await self._mark_ended()

    async def _synthesize_pcm(self, question: OutgoingQuestion) -> bytes | None:
        pcm = None
        voice = self.voices.get(str(question.persona_id))
        if self.engines.synthesize_directed is not None:
            try:
                pcm = await asyncio.to_thread(self.engines.synthesize_directed, question.text, voice,
                                              getattr(question, 'delivery', None))
            except Exception:
                logger.warning('directed TTS failed for turn %s; falling back', question.turn_id, exc_info=True)
        if not pcm and self.engines.synthesize is not None:
            try:
                pcm = await asyncio.to_thread(self.engines.synthesize, question.text, voice)
            except Exception:
                logger.warning('TTS failed for turn %s; sending text only', question.turn_id, exc_info=True)
        return pcm

    def _can_deliver_question(self, turn_id: str) -> bool:
        can_deliver = getattr(self.handler, 'can_deliver_question', None)
        return can_deliver is None or can_deliver(turn_id)

    async def _save_question_checkpoint(self) -> None:
        snapshot = getattr(self.handler, 'recovery_snapshot', None)
        if snapshot is not None:
            await self.send_json('session.checkpoint', {
                'schemaVersion': 1,
                'snapshot': snapshot(elapsed_sec=self._elapsed_sec(), voices=self.voices),
            })

    async def _send_question(self, question: OutgoingQuestion, *, first_question: bool = False) -> None:
        cached = self._pre_synthesized.pop(question.turn_id, None)
        interrupted_turn = cached[2] if cached is not None else None
        if interrupted_turn is None:
            self._listening = None                 # 질문을 말하는 동안은 듣지 않는다
        if first_question:
            # 첫 질문 합성 중 연결이 끊겨도 BE가 회차를 재개할 수 있어야 한다.
            await self._save_question_checkpoint()
        if cached is not None:
            pcm, started, _ = cached
        else:
            started = time.perf_counter()
            pcm = await self._synthesize_pcm(question)
        if self.closed or self.ended:
            return
        if not self._can_deliver_question(question.turn_id):
            await self.handler.on_unasked_question_timeout(question, interrupted_turn=interrupted_turn)
            return
        if not first_question:
            await self._save_question_checkpoint()
        audio = None
        if pcm:
            self._utterances += 1
            audio = {'utteranceId': f'{question.turn_id}-u{self._utterances}',
                     'durationMs': len(pcm) * 1000 // (OUT_RATE * 2)}
        metrics = self._metrics.setdefault(question.turn_id, {})
        while True:
            async with self._send_lock:
                if self.closed or self.ended:
                    return
                original_ended = self._turn_end_events.get(interrupted_turn) if interrupted_turn else None
                if original_ended is None or original_ended.is_set():
                    allowed = await self._deliver_question(question, audio, pcm, started, metrics, interrupted_turn)
                    break
            # 원래 답변이 먼저 끝났으면 turn.end 송신을 마친 뒤 끼어든다.
            await original_ended.wait()
        if not allowed:
            self._metrics.pop(question.turn_id, None)
            await self.handler.on_unasked_question_timeout(question, interrupted_turn=interrupted_turn)
            return
        self._start_listening(question.turn_id, playback_sec=(audio['durationMs'] / 1000.0) if audio else 0.0)

    async def _deliver_question(self, question, audio, pcm, started, metrics, interrupted_turn) -> bool:
        # 송신 락 안에서 마지막 마감 검사를 마친 뒤에만 원래 마이크를 끊는다.
        if not self._can_deliver_question(question.turn_id):
            return False
        try:
            if interrupted_turn is not None and self._listening == interrupted_turn:
                self._listening = None
                self._drop_stream()
                captured = bytes(self._collector.audio) if self._collector.speech_started else b''
                answer_audio = self._take_answer_audio(interrupted_turn) or captured
                self._seq += 1
                await self._send_text(json.dumps(be_contract.envelope('turn.end', {
                    'turnId': interrupted_turn, 'reason': 'INTERRUPTED', 'speechEndMs': None,
                }, self._seq), ensure_ascii=False))
                if hasattr(self.handler, 'on_turn_interrupted') and captured and answer_audio:
                    self._spawn(self._hand_over_interrupted(interrupted_turn, answer_audio,
                                                            {'source': 'interrupted-partial', 'keyterms': None}))
            self._seq += 1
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
        return True

    async def _release(self, ready: dict, *, event_type: str = 'session.ready') -> None:
        """session.ready(또는 session.resumed)를 보내고, 그동안 모아 둔 송신(첫 question.ask 등)을 순서대로 보낸다."""
        held, self._held = self._held or [], None
        await self.send_json(event_type, ready)
        for item in held:
            if item[0] == 'question':
                await self._send_question(item[1], first_question=event_type == 'session.ready')
            else:
                await self.emit_event(item[1], item[2])

    async def _mark_ended(self) -> None:
        if self.ended:
            return
        self.ended = True
        self._listening = None
        if self._close_socket is not None:
            self._spawn(self._close_after_send())

    async def _close_after_send(self) -> None:
        async with self._send_lock:                # 마지막 송신이 끝난 뒤 닫는다
            self.closed = True
        try:
            await self._close_socket()
        except Exception:
            pass

    # ------------------------------------------------------------ 받기

    async def handle_text(self, raw: str) -> None:
        try:
            message = json.loads(raw)
            type_, data = message.get('type'), message.get('data') or {}
            if not isinstance(data, dict):
                raise ValueError('data must be an object')
        except (ValueError, AttributeError):
            await self.send_error('INVALID_EVENT', '올바른 JSON 메시지가 아닙니다.', fatal=False)
            return
        if type_ == 'session.start':
            await self._on_start(data)
        elif type_ == 'session.resume':
            await self._on_resume(data)
        elif self.handler is None:
            await self.send_error('INVALID_EVENT', 'session.start 전에는 다른 메시지를 받을 수 없습니다.', fatal=False)
        elif type_ == 'session.end':
            self._listening = None
            self._drop_stream()
            await self._call_session_end('USER')
        elif type_ == 'answer.finish':
            turn_id = str(data.get('turnId') or self._listening or '')
            if self._listening is not None and turn_id == self._listening:
                self._end_turn(turn_id, 'MANUAL')
            else:
                await self.send_error('INVALID_EVENT', '현재 답변 중인 질문이 아닙니다.', fatal=False, turn_id=turn_id)
        elif type_ == 'answer.text':
            await self._on_answer_text(data)
        elif type_ == 'calibration.skip':
            if self._calibrator is not None:
                self._calibrated.set()
        elif type_ == 'session.pause':
            await self._on_pause()
        else:
            await self.send_error('INVALID_EVENT', f'알 수 없는 메시지: {type_}', fatal=False)

    async def handle_audio(self, frame: bytes) -> None:
        if len(frame) != FRAME_BYTES:
            self.invalid_frames += 1
            if self.invalid_frames in (1, 10, 100) or self.invalid_frames % 1000 == 0:
                logger.warning('dropped audio frame of %d bytes (expected %d); %d so far',
                               len(frame), FRAME_BYTES, self.invalid_frames)
            return
        if self._calibrator is not None and self._vad is not None:
            step = self._calibrator.feed(frame, bool(self._vad(frame)))
            if step == 'speech':
                self._spawn(self.send_json('calibration.prompt', {
                    'stage': 'speech', 'timeoutMs': self._calibrator.speech_timeout_ms,
                    'message': mic_calibration.PROMPTS['speech']}))
            elif step == 'done':
                self._calibrated.set()
            return
        turn_id = self._listening
        if turn_id is None or self._vad is None:
            return
        if self._stream is None and self._stream_turn != turn_id:
            self._open_stream(turn_id)
        if self._stream is not None and self._stream_turn == turn_id:
            self._stream.send(frame)
        self._keep_answer_audio(turn_id, frame)
        event = self._collector.feed(frame, self._is_speech(frame))
        if event == 'MAX_ANSWER':
            self._end_turn(turn_id, 'MAX_ANSWER')
        elif self._uses_text_turn(turn_id):
            self._text_turn_step(turn_id)
        elif event == 'CHECK':
            self._spawn(self._check_turn(turn_id, bytes(self._collector.audio), self._collector.speech_end_ms))

    async def close(self) -> None:
        """연결 자원을 정리한다. 복구 가능한 라운드는 다음 연결이 이어받는다."""
        if self._watchdog:
            self._watchdog.cancel()
        self._listening = None
        self._drop_stream()
        if self.started and not self.ended:
            detach = getattr(self.handler, 'on_transport_loss', None)
            if detach is None:
                await self._call_session_end('USER')
            else:
                detach()
        self.closed = True
        await self.drain()

    async def drain(self) -> None:
        while self._tasks:
            batch = tuple(self._tasks)
            await asyncio.gather(*batch, return_exceptions=True)
            # 이미 끝난 태스크만 있으면 gather가 콜백 실행 전에 반환할 수 있다.
            self._tasks.difference_update(batch)

    # ------------------------------------------------------------ 내부

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _on_start(self, data: dict) -> None:
        if self.handler is not None:
            await self.send_error('INVALID_EVENT', '이미 시작된 세션입니다.', fatal=False)
            return
        try:
            self.ctx = SessionContext.from_message(data)
        except (KeyError, ValueError, TypeError) as exc:
            await self.send_error('INVALID_EVENT', f'session.start 형식 오류: {exc}', fatal=True)
            return
        self._vad = self.engines.vad_factory()
        self.handler = self.handler_factory(self.transport)
        try:
            ready = await self.handler.on_session_start(self.ctx)
        except Exception as exc:
            logger.warning('session %s: on_session_start failed: %s', self.ctx.session_id, exc)
            await self.send_error(getattr(exc, 'code', None) or 'CONTEXT_LOAD_FAILED', str(exc) or type(exc).__name__,
                                  fatal=True)
            return
        for persona in (ready or {}).get('personas') or []:
            # ttsVoice(한국어 목소리 배정)는 내부용이라 session.ready 에서 뺀다
            self.voices[str(persona.get('personaId'))] = persona.pop('ttsVoice', None) or persona.get('voice')
        self.started = True
        self._session_started_at = time.monotonic()
        self._watchdog = asyncio.create_task(self._watch())
        if self.settings.calibration or bool(data.get('calibration')):
            # 수신 루프가 음성 프레임을 계속 받아야 하므로 보정은 태스크에서 하고, 끝난 뒤 session.ready 를 보낸다.
            self._spawn(self._calibrate_then_release(ready or {}))
        else:
            await self._release(ready or {})

    def _is_speech(self, frame: bytes) -> bool:
        speech = bool(self._vad(frame))
        return self._gate(frame, speech) if self._gate is not None else speech

    async def _calibrate_then_release(self, ready: dict) -> None:
        calibrator = mic_calibration.Calibrator()
        limit = (calibrator.ambient_ms + calibrator.speech_timeout_ms) / 1000 + 2
        await self.send_json('calibration.prompt', {'stage': 'ambient', 'durationMs': calibrator.ambient_ms,
                                                    'message': mic_calibration.PROMPTS['ambient']})
        self._calibrator = calibrator
        try:
            await asyncio.wait_for(self._calibrated.wait(), timeout=limit)
        except asyncio.TimeoutError:
            logger.info('session %s: mic calibration timed out (no audio frames?)', self.ctx.session_id if self.ctx else '-')
        self._calibrator = None
        result = calibrator.finish()
        if calibrator.noise:            # 음성 프레임을 하나도 못 받았으면 기준을 바꾸지 않는다
            self.calibration = result
            self._gate = mic_calibration.SpeechGate(result)
        metrics_logger.info(json.dumps({'event': 'mic_calibration', 'sessionId': self.ctx.session_id if self.ctx else None,
                                        **result.data()}, ensure_ascii=False))
        await self.send_json('calibration.result', {**result.data(), 'applied': self._gate is not None})
        if not self.ended and not self.closed:
            await self._release(ready)

    def _elapsed_sec(self) -> int:
        if self._session_started_at is None:
            return int(self._base_elapsed_sec)
        return int(self._base_elapsed_sec + max(0.0, time.monotonic() - self._session_started_at))

    async def _on_pause(self) -> None:
        pause_fn = getattr(self.handler, 'on_session_pause', None)
        if pause_fn is None:
            await self.send_error('UNSUPPORTED_EVENT', '일시정지(session.pause)는 아직 지원하지 않습니다.', fatal=False)
            return
        if self.ended:
            return
        listening = self._listening
        self._listening = None
        try:
            snapshot = await pause_fn(elapsed_sec=self._elapsed_sec(), voices=dict(self.voices))
        except Exception as exc:
            self._listening = listening
            logger.warning('session %s: on_session_pause failed: %s', self.ctx.session_id if self.ctx else '-', exc)
            await self.send_error('PAUSE_FAILED', '회차를 일시정지하지 못했습니다.', fatal=False)
            return
        self._drop_stream()
        if self._watchdog:
            self._watchdog.cancel()
            self._watchdog = None
        await self.send_json('session.paused', {
            'sessionId': self.ctx.session_id if self.ctx else '',
            'checkpoint': {'schemaVersion': 1, 'snapshot': snapshot},
        })
        await self._mark_ended()

    async def _on_resume(self, data: dict) -> None:
        if self.handler is not None:
            await self.send_error('INVALID_EVENT', '이미 시작된 세션입니다.', fatal=False)
            return
        handler = self.handler_factory(self.transport)
        resume_fn = getattr(handler, 'on_session_resume', None)
        if resume_fn is None:
            await self.send_error('UNSUPPORTED_EVENT', '회차 재개(session.resume)는 아직 지원하지 않습니다.', fatal=True)
            return
        checkpoint = data.get('checkpoint')
        snapshot = checkpoint.get('snapshot') if isinstance(checkpoint, dict) else None
        if not isinstance(snapshot, dict) or not snapshot:
            await self.send_error('INVALID_EVENT', 'session.resume 체크포인트가 없습니다.', fatal=True)
            return
        try:
            self.ctx = SessionContext.from_message(data)
        except (KeyError, ValueError, TypeError) as exc:
            await self.send_error('INVALID_EVENT', f'session.resume 형식 오류: {exc}', fatal=True)
            return
        self._vad = self.engines.vad_factory()
        self.handler = handler
        try:
            resumed = await resume_fn(self.ctx, snapshot)
        except Exception as exc:
            logger.warning('resume failed sessionId=%s errorType=%s', self.ctx.session_id, type(exc).__name__)
            await self.send_error(getattr(exc, 'code', None) or 'RESUME_FAILED', str(exc) or type(exc).__name__,
                                  fatal=True)
            return
        logger.info('resume handled sessionId=%.80r roundId=%.80r terminal=%s', self.ctx.session_id,
                    getattr(handler, 'round_id', None), bool(resumed and 'recoveredEnd' in resumed))
        if resumed and 'recoveredEnd' in resumed:
            await self.send_json('session.recoveredEnd', resumed['recoveredEnd'])
            await self._mark_ended()
            return
        for persona in (resumed or {}).get('personas') or []:
            self.voices[str(persona.get('personaId'))] = persona.pop('ttsVoice', None) or persona.get('voice')
        for pid, v in (snapshot.get('voices') or {}).items():
            self.voices.setdefault(str(pid), v)
        self._base_elapsed_sec = float(snapshot.get('elapsedSec') or 0)
        self._session_started_at = time.monotonic()
        self.started = True
        self._watchdog = asyncio.create_task(self._watch())
        await self._release(resumed or {}, event_type='session.resumed')

    async def _call_session_end(self, reason: str) -> None:
        end = getattr(self.handler, 'on_session_end', None)
        if end is None or self.ended:
            return
        try:
            if _accepts(end, 'elapsed_sec'):
                await end(reason, elapsed_sec=self._elapsed_sec())
            else:
                await end(reason)
        except Exception:
            logger.exception('on_session_end failed')

    async def _on_answer_text(self, data: dict) -> None:
        turn_id = str(data.get('turnId') or '')
        if self._listening is None or turn_id != self._listening:
            await self.send_error('INVALID_EVENT', '현재 답변 중인 질문이 아닙니다.', fatal=False, turn_id=turn_id)
            return
        self._listening = None
        self._turn_end_events.setdefault(turn_id, asyncio.Event())
        self._drop_stream()
        reason = str(data.get('reason') or 'MANUAL')
        self._spawn(self._finish_turn(turn_id, reason, b'', data.get('speechEndMs'),
                                      transcript=str(data.get('transcript') or '')))

    def _keep_answer_audio(self, turn_id: str, frame: bytes) -> None:
        """② 보고서용 음성에 프레임을 더한다. 상한을 넘으면 앞쪽(대개 말하기 전 무음)부터 버린다."""
        if self._answer_audio_turn != turn_id:
            self._answer_audio, self._answer_audio_turn = bytearray(), turn_id
        self._answer_audio.extend(frame)
        excess = len(self._answer_audio) - self._answer_audio_cap
        if excess > 0:
            del self._answer_audio[:excess]

    def _take_answer_audio(self, turn_id: str) -> bytes:
        """이 턴의 ② 음성을 꺼내고 버퍼를 비운다(다른 턴 것이면 빈 바이트)."""
        audio = bytes(self._answer_audio) if self._answer_audio_turn == turn_id else b''
        self._answer_audio, self._answer_audio_turn = bytearray(), None
        return audio

    def _start_listening(self, turn_id: str, *, playback_sec: float = 0.0) -> None:
        if self.ended or self.closed:
            return
        self._drop_stream()
        self.partial_text = ''
        self._text_check = {}
        self._collector.start(turn_id)
        self._answer_audio, self._answer_audio_turn = bytearray(), turn_id
        # 질문 TTS 재생이 끝난 시점부터 무응답 제한(NO_SPEECH)을 센다
        self._listen_since = time.monotonic() + max(0.0, playback_sec)
        self._listening = turn_id
        # 스트리밍 STT는 첫 오디오 프레임이 올 때 연다(TTS 재생 중 Deepgram 10초 유휴 종료 방지)
        if hasattr(self.handler, 'maybe_interrupt') and interruptions_enabled():
            self._spawn(self._interruption_watch(turn_id))

    def _open_stream(self, turn_id: str) -> None:
        self._drop_stream()
        self.partial_text = ''
        if self.engines.stream_factory is None:
            return
        keyterms = self._keyterms()
        try:
            if keyterms is not None and _accepts(self.engines.stream_factory, 'keyterms'):
                self._stream = self.engines.stream_factory(self._on_partial, keyterms=keyterms)
            else:
                self._stream = self.engines.stream_factory(self._on_partial)
            self._stream_turn = turn_id
        except Exception:
            logger.warning('streaming STT unavailable for turn %s; using whole-answer STT', turn_id, exc_info=True)

    async def _on_partial(self, text: str) -> None:
        self.partial_text = text

    def _keyterms(self) -> list[str] | None:
        """턴 로직이 세션 시작 때 읽어 둔 제안 용어 keyterm(아직 없으면 None → 엔진 기본값)."""
        terms = getattr(self.handler, 'stt_keyterms', None)
        return list(terms) if isinstance(terms, (list, tuple)) else None

    def _live_stt(self, metrics: dict) -> dict:
        """on_turn_end 에 넘길 실시간 전사 정보(판단용 ①). 보고서용 ② 정보는 rounds 가 따로 남긴다."""
        keyterms = self._keyterms()
        return {'source': metrics.get('stt') or 'whole-answer', 'stt_ms': metrics.get('stt_ms'),
                'keyterms': len(keyterms) if keyterms is not None else None}

    async def _hand_over_interrupted(self, turn_id: str, audio: bytes, stt: dict) -> None:
        try:
            await self.handler.on_turn_interrupted(turn_id, audio=audio, stt=stt)
        except Exception:
            logger.warning('on_turn_interrupted failed for turn %s', turn_id, exc_info=True)

    async def _interruption_watch(self, turn_id: str) -> None:
        """답변을 듣는 동안 PTSSAM_INTERRUPT_CHECK_SEC(기본 4초)마다 턴 로직에 끼어들기를 묻는다.
        판단 조건(시간 · 중간 전사 길이 · 횟수)은 턴 로직(마스터 오케스트레이터)이 정한다."""
        interval = float(os.environ.get('PTSSAM_INTERRUPT_CHECK_SEC', '4') or 4)
        speech_since = None
        while True:
            await asyncio.sleep(interval)
            if self._listening != turn_id or self.ended or self.closed:
                return
            if not self._collector.speech_started:
                continue
            speech_since = speech_since or time.monotonic() - interval
            partial = self.partial_text.strip()
            # 질문 조회보다 먼저 끼어들기 턴이 저장될 수 있으므로 판단 전부터 답변 저장을 보류한다.
            prepared = asyncio.Event()
            self._preparing_interruption = (turn_id, prepared)
            try:
                try:
                    question = await self.handler.maybe_interrupt(turn_id, partial, time.monotonic() - speech_since)
                except Exception:
                    logger.warning('interruption check failed for turn %s', turn_id, exc_info=True)
                    continue
                if question is not None:
                    await self._interrupt(turn_id, question)
                    return
            finally:
                self._preparing_interruption = None
                prepared.set()

    async def _interrupt(self, turn_id: str, question: OutgoingQuestion) -> None:
        """다른 위원이 끼어든다: TTS를 먼저 합성한 뒤, 준비된 순간 turn.end(INTERRUPTED) + question.ask를 0ms 간격으로 보낸다.
        rounds.interrupt_check 가 이미 DB에 끼어들기 턴을 커밋한 상태이므로, 합성 도중 VAD/수동 종료로
        self._listening 이 해제되었더라도 세션 종료·일시정지·시간 초과가 아니면 turn.end 완료 뒤 전달한다."""
        if self.ended or self.closed:
            return
        started = time.perf_counter()
        pcm = await self._synthesize_pcm(question)
        if self.ended or self.closed:
            return
        if not self._can_deliver_question(question.turn_id):
            # 복구가 끝나면 먼저 완료된 STT도 원래 질문의 답변으로 저장한다.
            await self.handler.on_unasked_question_timeout(question, interrupted_turn=turn_id)
            return
        self._pre_synthesized[question.turn_id] = (pcm, started, turn_id)
        try:
            await self.handler.send_interruption(question)
        except Exception:
            self._pre_synthesized.pop(question.turn_id, None)
            logger.exception('could not send the interruption question for turn %s', turn_id)

    def _take_stream(self, turn_id: str):
        stream, self._stream = (self._stream, None) if self._stream_turn == turn_id else (None, self._stream)
        if stream is not None:
            self._stream_turn = None
        return stream

    def _drop_stream(self) -> None:
        stream, self._stream, self._stream_turn = self._stream, None, None
        if stream is not None:
            self._spawn(stream.aclose())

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

    async def _check_turn(self, turn_id: str, audio: bytes, speech_end_ms: int | None = None) -> None:
        try:
            probability = await asyncio.to_thread(self.engines.turn_probability, audio)
        except Exception:
            logger.warning('Smart Turn failed; treating silence as end of turn', exc_info=True)
            probability = 1.0
        if self._listening != turn_id:
            return
        # Smart Turn 추론 중 사용자가 다시 말하기 시작했으면 스테일 결과를 폐기한다
        if speech_end_ms is not None and self._collector.speech_end_ms != speech_end_ms:
            return
        self._metrics.setdefault(turn_id, {}).update(smart_turn_ts=_epoch_ms(), turn_model='smart-turn',
                                                     turn_prob=round(probability, 4))
        if probability >= self.settings.smart_turn_threshold:
            self._end_turn(turn_id, 'VAD', audio)       # 판단한 그 오디오를 전사한다(판단 중 들어온 무음 제외)
        else:
            self._collector.reopen_silence()

    def _uses_text_turn(self, turn_id: str) -> bool:
        """이 턴을 Namo(글자)로 판단하나: 엔진이 있고 이 턴의 스트리밍 전사가 열려 있을 때. 아니면 Smart Turn(음성)."""
        return (self.engines.text_turn_probability is not None and self._stream is not None
                and self._stream_turn == turn_id)

    def _text_turn_step(self, turn_id: str) -> None:
        """Namo 판단(프레임마다 부른다). 무음이 silence_ms 를 넘으면 실시간 전사 글자가 바뀔 때마다 판단하고,
        "아직"이 이어져 무음이 turn_fallback_ms 에 닿으면 턴을 끝낸다."""
        collector = self._collector
        if not collector.speech_started or collector.silence_run_ms < self.settings.silence_ms:
            return
        if collector.silence_run_ms >= self.settings.turn_fallback_ms:
            self._metrics.setdefault(turn_id, {}).update(turn_model='namo', turn_decision='FALLBACK',
                                                         turn_check_ts=_epoch_ms())
            logger.info('turn %s: namo fallback after %d ms of silence', turn_id, collector.silence_run_ms)
            self._end_turn(turn_id, 'VAD')
            return
        text = self.partial_text.strip()
        key = (turn_id, collector.speech_end_ms, text)
        if not text or self._text_check.get('busy') or self._text_check.get('key') == key:
            return
        self._text_check.update(key=key, busy=True)
        self._spawn(self._check_text_turn(turn_id, text, collector.speech_end_ms, collector.silence_run_ms))

    async def _check_text_turn(self, turn_id: str, text: str, speech_end_ms: int | None, silence_ms: int) -> None:
        started = time.perf_counter()
        try:
            probability = await asyncio.to_thread(self.engines.text_turn_probability, text)
        except Exception:
            logger.warning('namo turn check failed for turn %s; waiting for the silence fallback', turn_id,
                           exc_info=True)
            probability = None
        finally:
            self._text_check['busy'] = False
        if self._listening != turn_id or self._collector.speech_end_ms != speech_end_ms:
            return                                 # 판단 중 다시 말했거나 턴이 이미 끝났다(늦게 온 판단은 버린다)
        if probability is None:
            return
        done = probability >= self.settings.namo_threshold
        check_ms = round((time.perf_counter() - started) * 1000)
        self._metrics.setdefault(turn_id, {}).update(turn_model='namo', turn_prob=round(probability, 4),
                                                     turn_decision='END' if done else 'WAIT',
                                                     turn_check_ts=_epoch_ms(), turn_check_ms=check_ms)
        logger.info('turn %s: namo p=%.3f -> %s (silence %d ms, %d ms)', turn_id, probability,
                    'END' if done else 'WAIT', silence_ms, check_ms)
        if done:
            self._end_turn(turn_id, 'VAD')

    def _end_turn(self, turn_id: str, reason: str, audio: bytes | None = None) -> None:
        if self._listening != turn_id:
            return
        self._listening = None                     # 이 턴의 프레임은 더 받지 않는다
        self._turn_end_events.setdefault(turn_id, asyncio.Event())
        if audio is None:
            audio = bytes(self._collector.audio) if self._collector.speech_started else b''
        speech_end = self._collector.speech_end_ms if reason != 'NO_SPEECH' else None
        answer_audio = self._take_answer_audio(turn_id)
        stream = self._take_stream(turn_id)
        if stream is not None and (reason == 'NO_SPEECH' or not audio):
            self._spawn(stream.aclose())
            stream = None
        self._spawn(self._finish_turn(turn_id, reason, audio, speech_end, stream=stream, answer_audio=answer_audio))

    async def _finish_turn(self, turn_id: str, reason: str, audio: bytes, speech_end_ms: int | None,
                           transcript: str | None = None, stream: Any = None, answer_audio: bytes | None = None) -> None:
        """audio = VAD 버퍼(턴 판단 · 스트림 실패 때 대체 전사), answer_audio = ② 보고서용 음성(듣는 동안 받은 프레임 전부)."""
        try:
            await self.send_json('turn.end', {'turnId': turn_id, 'reason': reason, 'speechEndMs': speech_end_ms})
        finally:
            ev = self._turn_end_events.get(turn_id)
            if ev is not None:
                ev.set()
        metrics = self._metrics.setdefault(turn_id, {})
        metrics.update(reason=reason, speech_end=speech_end_ms, turn_end_sent_ts=_epoch_ms(),
                       vad_audio_ms=len(audio or b'') * 1000 // BYTES_PER_SEC,
                       answer_audio_ms=len(answer_audio or b'') * 1000 // BYTES_PER_SEC)
        if transcript is None and stream is not None:
            started = time.perf_counter()
            try:
                transcript = await stream.finish()
                if not (transcript or '').strip() and audio and reason != 'NO_SPEECH':
                    logger.warning('streaming STT returned empty for turn %s; re-transcribing the whole answer', turn_id)
                    transcript = None
                else:
                    metrics['stt'] = 'stream'
                    metrics['stt_model_versions'] = getattr(stream, 'model_versions', None) or None
            except Exception as exc:
                logger.warning('streaming STT failed for turn %s (%s); re-transcribing the whole answer',
                               turn_id, type(exc).__name__)
                transcript = None
            finally:
                await stream.aclose()
            metrics['stt_ms'] = round((time.perf_counter() - started) * 1000)
        if transcript is None:
            transcript = ''
            if audio and reason != 'NO_SPEECH':
                started = time.perf_counter()
                keyterms = self._keyterms()
                try:
                    if keyterms is not None and _accepts(self.engines.transcribe, 'keyterms'):
                        transcript = await asyncio.to_thread(self.engines.transcribe, audio, keyterms=keyterms)
                    else:
                        transcript = await asyncio.to_thread(self.engines.transcribe, audio)
                    metrics['stt'] = 'whole-answer'
                except Exception:
                    logger.warning('STT failed for turn %s; passing empty transcript', turn_id, exc_info=True)
                metrics['stt_ms'] = round((time.perf_counter() - started) * 1000)
        try:
            preparation = self._preparing_interruption
            if preparation and preparation[0] == turn_id:
                await preparation[1].wait()
            if _accepts(self.handler.on_turn_end, 'stt'):
                if reason == 'NO_SPEECH':
                    stt = {'source': 'no-speech'}
                elif not audio and not answer_audio and metrics.get('stt') is None:
                    stt = {'source': 'text'}            # answer.text(개발용)
                elif not audio and metrics.get('stt') is None:
                    stt = {'source': 'none'}            # VAD 가 말을 못 잡아 실시간 전사 없음(② 음성은 있음)
                else:
                    stt = self._live_stt(metrics)
                if metrics.get('stt_model_versions'):
                    stt['model_versions'] = metrics['stt_model_versions']
                report_audio = (answer_audio or audio) if reason != 'NO_SPEECH' else None
                await self.handler.on_turn_end(turn_id, transcript, reason, speech_end_ms,
                                               audio=report_audio or None, stt=stt)
            else:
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

    @router.websocket(WS_PATH)
    async def ws_sessions(websocket: WebSocket):
        if not authorized(websocket.headers):
            await websocket.close(code=1008)        # accept 전 → 클라이언트에는 HTTP 403
            return
        await websocket.accept()
        try:
            engines = (engines_factory or default_engines)()
        except Exception:
            logger.exception('voice engines unavailable')
            await websocket.close(code=1011)
            return
        session = AudioSession(websocket.send_text, websocket.send_bytes,
                               handler_factory=handler_factory or _default_handler_factory, engines=engines,
                               close=websocket.close)
        try:
            while not session.closed:
                message = await websocket.receive()
                if message.get('type') == 'websocket.disconnect':
                    break
                if message.get('bytes') is not None:
                    await session.handle_audio(message['bytes'])
                elif message.get('text') is not None:
                    await session.handle_text(message['text'])
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            await session.close()
    return router


router = create_router()
