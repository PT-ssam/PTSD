"""회차 질문 음성(OpenAI TTS, 캐시)과 답변 최종 재전사(로컬 STT).

예전 PoC 화면 서버(web_demo.py)에 있던 함수 중 rounds · modes 가 쓰는 것만 옮겼다. 동작은 같다.
- synthesize_judge_question: 질문 음성 미리 만들기(rounds.prefetch_audio). 같은 글자·목소리·말투는 캐시에서 돌려준다.
- local_transcribe: 답변 최종 재전사(rounds._final_transcript). faster-whisper 는 `--extra stt-lab` 으로 설치했을 때만,
  sensevoice · zipformer-ko 는 models/voice 에 모델이 있을 때만 쓸 수 있다. 운영 음성 회차의 최종 전사는 Deepgram 이다.
"""
from __future__ import annotations

import gc
import hashlib
import inspect
import logging
import os
import subprocess
import threading
import time
from collections import OrderedDict
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger('ptssam.voice')

# ---------------------------------------------------------------- 질문 음성(TTS)

QUESTION_TTS_MODEL = os.environ.get('QUESTION_TTS_MODEL', 'gpt-4o-mini-tts-2025-12-15')
JUDGE_VOICES = {'J1': 'cedar', 'J2': 'marin', 'J3': 'ash', 'J4': 'coral', 'J5': 'sage'}
_ALLOWED_VOICES = set(JUDGE_VOICES.values()) | {'alloy', 'ballad', 'echo', 'fable', 'nova', 'onyx', 'shimmer', 'verse'}
JUDGE_TTS_INSTRUCTIONS = (
    "You are a member of a Korean public-procurement proposal review panel, asking the presenter a question "
    "face to face. Speak natural, native, conversational Korean — like a real person talking across a table, "
    "not reading a script or making an announcement. Calm, attentive, professional; moderate pace with natural "
    "pauses at commas and a slight rise at the end of questions. Pronounce numbers, units and English acronyms "
    "the way Korean professionals say them aloud."
)

_tts_lock = threading.Lock()
_tts_cache: OrderedDict[str, bytes] = OrderedDict()
_tts_inflight: dict[str, threading.Event] = {}
_tts_client = None


def synthesize_judge_question(text: str, judge_key: str | None, *, voice: str | None = None,
                              instructions: str | None = None) -> bytes:
    """질문 음성(mp3, 캐시). `voice`/`instructions` 는 커스텀 모드 위원 설정(modes.resolve_tts)이 있으면 그것을 쓴다."""
    voice = voice if voice in _ALLOWED_VOICES else JUDGE_VOICES.get(judge_key or '', JUDGE_VOICES['J2'])
    return _synthesize(text, voice, QUESTION_TTS_MODEL, instructions or JUDGE_TTS_INSTRUCTIONS)


def _synthesize(text: str, voice: str, model: str, instructions: str) -> bytes:
    global _tts_client
    tone = hashlib.sha1(instructions.encode('utf-8')).hexdigest()[:10]   # 같은 질문도 말투가 다르면 다른 음성
    cache_key = f'ko:{model}:{voice}:{tone}:{text}'
    with _tts_lock:
        cached = _tts_cache.get(cache_key)
        if cached is not None:
            _tts_cache.move_to_end(cache_key)
            return cached
        inflight = _tts_inflight.get(cache_key)
        if inflight is None:
            _tts_inflight[cache_key] = threading.Event()   # 먼저 온 요청이 만들고, 동시에 온 요청은 기다린다
        if _tts_client is None:
            from openai import OpenAI
            _tts_client = OpenAI()
        client = _tts_client
    if inflight is not None:
        inflight.wait(timeout=30)
        with _tts_lock:
            cached = _tts_cache.get(cache_key)
        return cached if cached is not None else _synthesize(text, voice, model, instructions)
    try:
        return _synthesize_uncached(client, cache_key, text, voice, model, instructions)
    finally:
        with _tts_lock:
            event = _tts_inflight.pop(cache_key, None)
        if event is not None:
            event.set()


def _synthesize_uncached(client, cache_key: str, text: str, voice: str, model: str, instructions: str) -> bytes:
    from .tracing import span
    started = time.perf_counter()
    with span('tts', run_type='tool', inputs={'model': model, 'voice': voice, 'chars': len(text)}) as run:
        audio = client.audio.speech.create(model=model, voice=voice, input=text, instructions=instructions,
                                           response_format='mp3').read()
        run.outputs({'audio_bytes': len(audio), 'latency_ms': round((time.perf_counter() - started) * 1000)})
    logger.info('TTS %s/%s: %d chars -> %d bytes in %dms', model, voice, len(text), len(audio),
                round((time.perf_counter() - started) * 1000))
    with _tts_lock:
        _tts_cache[cache_key] = audio
        _tts_cache.move_to_end(cache_key)
        while len(_tts_cache) > 512:
            _tts_cache.popitem(last=False)
    return audio


# ---------------------------------------------------------------- 답변 최종 재전사(로컬 STT)

# 이름 → (HF 캐시 저장소, 기본 CPU 스레드). turbo 는 large-v3-turbo int8(small 보다 한국어가 정확, 23초 답변 약 4초/8스레드)
FASTER_WHISPER_MODELS = {
    'faster-whisper': ('Systran--faster-whisper-small', 4),
    'faster-whisper-turbo': ('mobiuslabsgmbh--faster-whisper-large-v3-turbo', 8),
}
_model_lock = threading.Lock()
_model_cache: OrderedDict[str, object] = OrderedDict()


def voice_models_dir() -> Path:
    return Path(__file__).resolve().parents[2] / 'models' / 'voice'


def _cached_model(key: str, factory):
    with _model_lock:
        if key in _model_cache:
            _model_cache.move_to_end(key)
            return _model_cache[key]
        while len(_model_cache) >= 3:
            _model_cache.popitem(last=False)
            gc.collect()
        _model_cache[key] = factory()
        return _model_cache[key]


def decode_audio_16k(audio_bytes: bytes):
    import numpy as np
    proc = subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-i', 'pipe:0',
                           '-f', 'f32le', '-ar', '16000', '-ac', '1', 'pipe:1'],
                          input=audio_bytes, capture_output=True, check=True, timeout=45)
    # 쓰기 가능한 배열로 복사한다(읽기 전용 버퍼를 받으면 죽는 네이티브 특징 추출기가 있다)
    return np.frombuffer(proc.stdout, dtype=np.float32).copy()


def local_transcribe(model: str, audio_bytes: bytes, language: str, *, log: bool = True,
                     hotwords: Sequence[str] | None = None) -> str:
    """`hotwords`: 제안 용어 사전 상위 용어(점수 순). faster-whisper 에만 힌트로 쓴다."""
    if not log:
        return _transcribe(model, audio_bytes, language, hotwords=hotwords)
    from .tracing import span
    started = time.perf_counter()
    with span('stt', run_type='tool', inputs={'model': model, 'audio_bytes': len(audio_bytes), 'language': language,
                                              'hotword_terms': len(hotwords or ())}) as run:
        text = _transcribe(model, audio_bytes, language, hotwords=hotwords)
        run.outputs({'chars': len(text), 'latency_ms': round((time.perf_counter() - started) * 1000)})
    logger.info('STT %s: %d audio bytes -> %d chars in %dms', model, len(audio_bytes), len(text),
                round((time.perf_counter() - started) * 1000))
    return text


@lru_cache(maxsize=8)
def transcribe_hint_parameter(engine_type: type) -> str:
    """설치된 faster-whisper 가 `hotwords` 를 받으면 그것을, 아니면 `initial_prompt` 를 쓴다(1.2.1 은 hotwords 지원)."""
    try:
        parameters = inspect.signature(engine_type.transcribe).parameters
    except (TypeError, ValueError):
        return 'initial_prompt'
    return 'hotwords' if 'hotwords' in parameters else 'initial_prompt'


def whisper_hint_options(engine, terms: Sequence[str]) -> dict:
    """용어 목록 → transcribe() 인자. Whisper 가 프롬프트를 223토큰에서 자르므로 실제 토크나이저로 200토큰 안에 맞춘다."""
    from .term_dictionary import hotword_prompt
    tokenizer = getattr(engine, 'hf_tokenizer', None)
    count = None
    if tokenizer is not None and hasattr(tokenizer, 'encode'):
        def count(text: str) -> int:
            return len(tokenizer.encode(' ' + text, add_special_tokens=False).ids)
    prompt = hotword_prompt(terms, count_tokens=count)
    return {transcribe_hint_parameter(type(engine)): prompt} if prompt else {}


def _transcribe(model: str, audio_bytes: bytes, language: str, *, hotwords: Sequence[str] | None = None) -> str:
    samples = decode_audio_16k(audio_bytes)
    model_dir = voice_models_dir()
    if model in FASTER_WHISPER_MODELS:
        from faster_whisper import WhisperModel
        repo, threads = FASTER_WHISPER_MODELS[model]
        cache = Path.home() / '.cache' / 'huggingface' / 'hub' / f'models--{repo}' / 'snapshots'
        snapshots = sorted(cache.glob('*'), key=lambda path: path.stat().st_mtime, reverse=True)
        if not snapshots:
            raise RuntimeError(f'{model} 가중치 캐시를 찾지 못했습니다 ({repo}).')
        threads = int(os.environ.get('PTSSAM_FINAL_STT_THREADS', threads))
        engine = _cached_model(model, lambda: WhisperModel(str(snapshots[0]), device='cpu', compute_type='int8',
                                                            cpu_threads=threads))
        hints = whisper_hint_options(engine, hotwords) if hotwords else {}
        segments, _ = engine.transcribe(samples, language=language, beam_size=1, vad_filter=False, **hints)
        return ' '.join(part.text.strip() for part in segments).strip()

    if model == 'sensevoice':
        import sherpa_onnx
        folder = model_dir / 'sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17'
        engine = _cached_model('sensevoice', lambda: sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=str(folder / 'model.int8.onnx'), tokens=str(folder / 'tokens.txt'), num_threads=4,
            sample_rate=16000, feature_dim=80, provider='cpu', language='ko' if language == 'ko' else 'en',
            use_itn=True))
        stream = engine.create_stream()
        stream.accept_waveform(16000, samples)
        engine.decode_stream(stream)
        result = stream.result
        return (result if isinstance(result, str) else result.text).strip()

    if model == 'zipformer-ko':
        if language != 'ko':
            raise RuntimeError('현재 내려받은 Zipformer 체크포인트는 한국어 전용입니다.')
        import sherpa_onnx
        folder = model_dir / 'sherpa-onnx-streaming-zipformer-korean-2024-06-16'
        engine = _cached_model('zipformer-ko', lambda: sherpa_onnx.OnlineRecognizer.from_transducer(
            tokens=str(folder / 'tokens.txt'), encoder=str(folder / 'encoder-epoch-99-avg-1.int8.onnx'),
            decoder=str(folder / 'decoder-epoch-99-avg-1.int8.onnx'),
            joiner=str(folder / 'joiner-epoch-99-avg-1.int8.onnx'), bpe_vocab=str(folder / 'bpe.model'),
            modeling_unit='bpe', num_threads=4, sample_rate=16000, feature_dim=80,
            decoding_method='greedy_search', provider='cpu'))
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

    raise ValueError(f'지원하지 않는 로컬 STT 모델입니다: {model}')
