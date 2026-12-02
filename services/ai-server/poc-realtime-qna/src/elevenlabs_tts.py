"""ElevenLabs TTS — 위원 질문 음성(PTSSAM_TTS_PROVIDER=elevenlabs). 무료→유료 전환은 환경변수만 바꾼다.

요청: POST https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/stream?output_format=…
  headers xi-api-key, body {text, model_id, language_code:'ko'} → 오디오 바이트(스트리밍).

환경변수(이름만, 값은 .env):
  ELEVENLABS_MODEL            기본 모델. 기본 eleven_flash_v2_5(첫 음성 0.2~0.4초, 감정 태그 없음)
  ELEVENLABS_EMOTION_MODEL    감정(mood)이 있을 때만 쓰는 모델(예: eleven_v4_turbo). 비우면 늘 ELEVENLABS_MODEL
  ELEVENLABS_VOICE_MAP        JSON {위원키|OpenAI목소리|Gemini목소리|male|female|default: voice_id}. 기본은 premade
  ELEVENLABS_API_KEYS         쉼표로 여러 키. 없으면 ELEVENLABS_API_KEY, ELEVENLABS_API_KEY_2 … _N
  ELEVENLABS_KEY_COOLDOWN_SEC 401·402(한도/권한)로 뺀 키를 다시 시도하기까지(기본 3600). 429 는 60초
  ELEVENLABS_OUTPUT_FORMAT    기본 mp3_44100_128 (세션 오디오 계층은 stream_question(..., 'pcm_24000'))

감정 태그([angry] [sighs] …)는 태그를 지원하는 v3 · v4 계열 모델에서만 붙이고, 다른 모델(flash · multilingual v2)이면
지우고 보낸다(태그를 읽어 버리지 않게).
키 값은 절대 로그에 남기지 않는다(키 순번만).
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass

import httpx

log = logging.getLogger('ptssam.voice')

BASE_URL = 'https://api.elevenlabs.io/v1'
DEFAULT_MODEL = 'eleven_flash_v2_5'
DEFAULT_OUTPUT = 'mp3_44100_128'
ROTATE_STATUS = (401, 402, 429)

# premade(무료 등급 API 에서 쓸 수 있는 기본 제공 목소리). 라이브러리 목소리는 무료에서 402 paid_plan_required.
PREMADE = {'Eric': 'cjVigY5qzO86Huf0OWal', 'Sarah': 'EXAVITQu4vr4xnSDxMaL', 'Adam': 'pNInz6obpgDQGcFmaJgB',
           'Brian': 'nPczCjzI2devNBz1zQrb', 'George': 'JBFqnCBsd6RMkjVDRZzb', 'Alice': 'Xb7hH8MSUJpSbSDYk0k2',
           'Lily': 'pFZP5JQG7iQjIQuC4Bku'}
_P = PREMADE
# 앱 위원 목소리(OpenAI 이름) → 같은 성별 premade. 기본 위원 J1~J5(cedar marin ash coral sage)는 서로 겹치지 않는다.
DEFAULT_VOICE_MAP = {
    'cedar': _P['Brian'], 'ash': _P['Adam'], 'echo': _P['Eric'], 'onyx': _P['George'], 'ballad': _P['Eric'],
    'verse': _P['George'], 'fable': _P['Eric'], 'alloy': _P['Eric'],
    'marin': _P['Lily'], 'coral': _P['Sarah'], 'sage': _P['Alice'], 'shimmer': _P['Sarah'], 'nova': _P['Lily'],
    # Gemini 목소리 이름으로도 찾을 수 있게(tools/elevenlabs_tts_cases.VOICE_OF 와 같은 짝)
    'charon': _P['Brian'], 'orus': _P['Adam'], 'iapetus': _P['George'], 'algieba': _P['Eric'],
    'alnilam': _P['Adam'], 'achird': _P['George'],
    'kore': _P['Lily'], 'leda': _P['Sarah'], 'aoede': _P['Alice'], 'despina': _P['Sarah'], 'sulafat': _P['Alice'],
    'male': _P['Eric'], 'female': _P['Sarah'], 'default': _P['Sarah'],
}

# mood → 첫머리 오디오 태그(v3 · v4 계열). 앱의 위원 성향(modes.persona_tts_instructions 의 Attitude 줄)에서 mood 를 고른다.
MOOD_TAGS = {'warm': '[warmly]', 'firm': '[firmly]', 'skeptical': '[skeptical]', 'pressing': '[annoyed]',
             'frustrated': '[frustrated]', 'angry': '[angry]', 'urgent': '[urgently]', 'calm': '', 'neutral': ''}
# 첫 쉼표 뒤에 넣는 중간 태그(11/25 tools/elevenlabs_tts_cases 실험과 같은 위치): (쉼표 순번, 태그)
MOOD_MID_TAGS = {'warm': (1, '[chuckles]'), 'skeptical': (1, '[pause]'), 'pressing': (0, '[sighs]'),
                 'frustrated': (0, '[sighs]')}
# 영어 소문자 오디오 태그만 지운다([참고] 같은 한국어 대괄호는 대사로 둔다).
_TAG_RE = re.compile(r'\[[a-z][a-z \-]{0,30}\]\s*')


class ElevenLabsError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


@dataclass
class Clip:
    audio: bytes
    latency_ms: int        # 요청 → 마지막 바이트
    first_byte_ms: int     # 요청 → 첫 오디오 바이트(스트리밍)
    model: str
    voice_id: str
    key_index: int         # 1부터. 로그·보고용(키 값 아님)
    text: str              # 실제로 보낸 대사(태그 반영)


# ---------------------------------------------------------------- 설정

def model_for(mood: str | None = None) -> str:
    base = (os.environ.get('ELEVENLABS_MODEL') or DEFAULT_MODEL).strip()
    emotion = (os.environ.get('ELEVENLABS_EMOTION_MODEL') or '').strip()
    return emotion if (mood and MOOD_TAGS.get(mood) and emotion) else base


# 오디오 태그를 지원하는 모델 계열: eleven_v3 · eleven_v3_conversational · eleven_v4 · eleven_v4_turbo
_TAG_MODEL_FAMILIES = ('v3', 'v4')


def supports_tags(model: str) -> bool:
    name = (model or '').lower()
    return any(family in name for family in _TAG_MODEL_FAMILIES)


def supports_speed(model: str) -> bool:
    """voice_settings.speed 를 반영하는 모델인지. v4 계열은 Stability · Similarity 만 쓴다(12/1 실측: speed 1.0과 1.2의
    오디오 길이 2.88s · 2.96s 로 차이 없음, 오류도 없음 → 보내지 않는다)."""
    return 'v4' not in (model or '').lower()


def strip_tags(text: str) -> str:
    return re.sub(r'\s{2,}', ' ', _TAG_RE.sub('', text or '')).strip()


def prepare_text(text: str, model: str, mood: str | None = None) -> str:
    """태그 지원 모델(v3 · v4)이면 mood 태그를 맨 앞(+중간 태그)에 붙이고(이미 태그로 시작하면 그대로), 아니면 모든 오디오 태그를 지운다."""
    text = (text or '').strip()
    if not supports_tags(model):
        return strip_tags(text)
    tag = MOOD_TAGS.get(mood or '', '')
    if tag and not text.startswith('['):
        mid = MOOD_MID_TAGS.get(mood or '')
        if mid:
            parts = text.split(', ')
            if mid[0] < len(parts) - 1:
                parts[mid[0] + 1] = f'{mid[1]} {parts[mid[0] + 1]}'
                text = ', '.join(parts)
        return f'{tag} {text}'
    return text


def mood_from_instructions(instructions: str | None) -> str | None:
    """OpenAI 용 위원 지시문(Attitude 줄) → mood. 기본 위원(성향 없음)은 None → 빠른 기본 모델."""
    text = (instructions or '').lower()
    if 'attitude: warm' in text:
        return 'warm'
    if 'attitude: cool, skeptical' in text:
        return 'skeptical'
    return None


def voice_map() -> dict[str, str]:
    mapping = dict(DEFAULT_VOICE_MAP)
    raw = (os.environ.get('ELEVENLABS_VOICE_MAP') or '').strip()
    if raw:
        try:
            extra = json.loads(raw)
        except ValueError:
            log.warning('ELEVENLABS_VOICE_MAP is not valid JSON; using premade defaults')
        else:
            if isinstance(extra, dict):
                mapping.update({str(k).lower(): str(v) for k, v in extra.items() if v})
    return mapping


def voice_for(openai_voice: str | None = None, judge_key: str | None = None, *, gemini_voice: str | None = None,
              gender: str | None = None) -> str:
    """위원키(J1, J1-…) → OpenAI 목소리 → Gemini 목소리 → 성별 → default 순으로 voice_id 를 찾는다."""
    from .voice_casting import voice_id as korean_voice_id
    korean = korean_voice_id(openai_voice)       # 위원별 한국어 목소리 배정(voice_casting.cast)
    if korean:
        return korean
    mapping = voice_map()
    seat = (judge_key or '').split('-')[0].lower()
    for key in (seat, openai_voice, gemini_voice, gender, 'default'):
        if key and key.lower() in mapping:
            return mapping[key.lower()]
    return PREMADE['Sarah']


# ---------------------------------------------------------------- 키 풀(순환 + 쿨다운)

def _env_keys() -> list[str]:
    raw = (os.environ.get('ELEVENLABS_API_KEYS') or '').strip()
    if raw:
        return [k.strip() for k in raw.split(',') if k.strip()]
    keys = [(os.environ.get('ELEVENLABS_API_KEY') or '').strip()]
    numbered = []
    for name, value in os.environ.items():
        m = re.fullmatch(r'ELEVENLABS_API_KEY_(\d+)', name)
        if m and value.strip():
            numbered.append((int(m.group(1)), value.strip()))
    keys += [v for _, v in sorted(numbered)]
    seen, out = set(), []
    for k in keys:
        if k and k not in seen:
            seen.add(k)
            out.append(k)
    return out


class KeyPool:
    """순서대로 쓰다가 401·402(한도/권한)·429 가 나면 다음 키로. 뺀 키는 쿨다운 동안 건너뛴다."""

    def __init__(self, keys: list[str]):
        self.keys = list(keys)
        self._until: dict[int, float] = {}
        self._lock = threading.Lock()

    def available(self) -> list[tuple[int, str]]:
        now = time.monotonic()
        with self._lock:
            return [(i, k) for i, k in enumerate(self.keys, 1) if self._until.get(i, 0) <= now]

    def mark_exhausted(self, index: int, status: int | None) -> None:
        default = '60' if status == 429 else '3600'
        name = 'ELEVENLABS_RATE_COOLDOWN_SEC' if status == 429 else 'ELEVENLABS_KEY_COOLDOWN_SEC'
        try:
            cooldown = float(os.environ.get(name, default))
        except ValueError:
            cooldown = float(default)
        with self._lock:
            self._until[index] = time.monotonic() + cooldown
        log.warning('ElevenLabs key #%d unavailable (HTTP %s); skipping it for %ds', index, status, cooldown)


_pool: KeyPool | None = None
_pool_sig: tuple[str, ...] = ()
_pool_lock = threading.Lock()


def pool() -> KeyPool:
    """환경변수의 키 목록이 바뀌면(테스트·재설정) 새 풀을 만든다. 같으면 쿨다운 기록을 유지한다."""
    global _pool, _pool_sig
    keys = tuple(_env_keys())
    with _pool_lock:
        if _pool is None or keys != _pool_sig:
            _pool, _pool_sig = KeyPool(list(keys)), keys
        return _pool


def configured() -> bool:
    return bool(_env_keys())


# ---------------------------------------------------------------- 합성

_client: httpx.Client | None = None
_client_lock = threading.Lock()


def _shared_client(timeout: float) -> httpx.Client:
    """연결을 재사용해 질문마다 TLS 핸드셰이크(수백 ms)를 다시 하지 않는다. httpx.Client 는 스레드 안전."""
    global _client
    with _client_lock:
        if _client is None or _client.is_closed:
            _client = httpx.Client(timeout=timeout)
        return _client

def _open_stream(client: httpx.Client, text: str, voice_id: str, model: str, output_format: str,
                 voice_settings: dict | None = None):
    """쓸 수 있는 키로 스트림을 연다(첫 바이트 전에 상태 확인 → 순환). (응답 컨텍스트, 응답, 키 순번)."""
    available = pool().available()
    if not available:
        raise ElevenLabsError('사용 가능한 ElevenLabs 키가 없습니다(모두 한도 초과·쿨다운 중이거나 미설정)')
    last: ElevenLabsError | None = None
    for index, key in available:
        ctx = client.stream('POST', f'{BASE_URL}/text-to-speech/{voice_id}/stream',
                            params={'output_format': output_format},
                            headers={'xi-api-key': key, 'accept': 'audio/mpeg' if output_format.startswith('mp3')
                                     else 'application/octet-stream'},
                            json={'text': text, 'model_id': model, 'language_code': 'ko',
                                  **({'voice_settings': voice_settings} if voice_settings else {})})
        resp = ctx.__enter__()
        if resp.status_code == 200:
            return ctx, resp, index
        try:
            detail = resp.read().decode('utf-8', 'replace')[:200]
        finally:
            ctx.__exit__(None, None, None)
        last = ElevenLabsError(f'HTTP {resp.status_code} (key #{index}): {detail}', resp.status_code)
        if resp.status_code in ROTATE_STATUS:
            pool().mark_exhausted(index, resp.status_code)
            continue
        raise last          # 400(잘못된 목소리·모델)·5xx 는 키를 바꿔도 같다
    raise last or ElevenLabsError('ElevenLabs 합성 실패')


def stream(text: str, *, voice_id: str, model: str | None = None, mood: str | None = None,
           output_format: str | None = None, client: httpx.Client | None = None,
           timeout: float = 30.0, voice_settings: dict | None = None) -> Iterator[bytes]:
    """오디오 조각을 받는 대로 내보낸다(세션 오디오 계층의 tts.start → BINARY → tts.end 용).
    키 순환은 첫 바이트 전에만 일어나므로, 조각이 나오기 시작하면 중간 실패는 그대로 예외."""
    model = model or model_for(mood)
    output_format = output_format or os.environ.get('ELEVENLABS_OUTPUT_FORMAT') or DEFAULT_OUTPUT
    body = prepare_text(text, model, mood)
    client = client or _shared_client(timeout)
    ctx, resp, _index = _open_stream(client, body, voice_id, model, output_format, voice_settings)
    try:
        for chunk in resp.iter_bytes():
            if chunk:
                yield chunk
    finally:
        ctx.__exit__(None, None, None)


def synthesize(text: str, *, voice_id: str, model: str | None = None, mood: str | None = None,
               output_format: str | None = None, client: httpx.Client | None = None,
               timeout: float = 30.0, voice_settings: dict | None = None) -> Clip:
    """전체 오디오(mp3 기본)를 돌려준다. 내부는 스트리밍 엔드포인트라 첫 바이트 지연도 같이 잰다."""
    model = model or model_for(mood)
    output_format = output_format or os.environ.get('ELEVENLABS_OUTPUT_FORMAT') or DEFAULT_OUTPUT
    body = prepare_text(text, model, mood)
    client = client or _shared_client(timeout)
    started = time.perf_counter()
    first = None
    chunks: list[bytes] = []
    ctx, resp, index = _open_stream(client, body, voice_id, model, output_format, voice_settings)
    try:
        for chunk in resp.iter_bytes():
            if chunk:
                if first is None:
                    first = time.perf_counter()
                chunks.append(chunk)
    finally:
        ctx.__exit__(None, None, None)
    audio = b''.join(chunks)
    if not audio:
        raise ElevenLabsError('오디오가 비어 있는 응답')
    end = time.perf_counter()
    return Clip(audio=audio, latency_ms=round((end - started) * 1000),
                first_byte_ms=round(((first or end) - started) * 1000), model=model, voice_id=voice_id,
                key_index=index, text=body)


# ---------------------------------------------------------------- 앱 연결(web_demo 와 세션 경로가 같이 쓴다)

def question_params(openai_voice: str | None, judge_key: str | None,
                    instructions: str | None) -> tuple[str, str | None, str]:
    """앱 위원 질문 → (voice_id, mood, model). web_demo 에 의존하지 않아 세션 오디오 계층에서도 그대로 쓴다."""
    mood = mood_from_instructions(instructions)
    return voice_for(openai_voice, judge_key), mood, model_for(mood)


def synthesize_question(text: str, judge_key: str | None, openai_voice: str | None = None,
                        instructions: str | None = None, **kwargs) -> Clip:
    voice_id, mood, model = question_params(openai_voice, judge_key, instructions)
    return synthesize(text, voice_id=voice_id, model=model, mood=mood, **kwargs)


def stream_question(text: str, judge_key: str | None, openai_voice: str | None = None,
                    instructions: str | None = None, output_format: str = 'pcm_24000', **kwargs) -> Iterator[bytes]:
    """세션 WS(AUDIO_OUT = pcm_s16le 24kHz mono)용 기본 형식은 pcm_24000."""
    voice_id, mood, model = question_params(openai_voice, judge_key, instructions)
    return stream(text, voice_id=voice_id, model=model, mood=mood, output_format=output_format, **kwargs)


# ---------------------------------------------------------------- 사용량(GET /v1/user/subscription)

def usage(timeout: float = 15.0) -> list[dict]:
    """키 순번별 남은 글자 수. 키 값은 돌려주지 않는다."""
    rows = []
    with httpx.Client(timeout=timeout) as client:
        for index, key in enumerate(pool().keys, 1):
            row: dict = {'key_index': index}
            try:
                resp = client.get(f'{BASE_URL}/user/subscription', headers={'xi-api-key': key})
                if resp.status_code != 200:
                    row['error'] = f'HTTP {resp.status_code}: {resp.text[:120]}'
                else:
                    data = resp.json()
                    used, limit = int(data.get('character_count') or 0), int(data.get('character_limit') or 0)
                    row.update(tier=data.get('tier'), used=used, limit=limit, remaining=max(limit - used, 0),
                               reset_unix=data.get('next_character_count_reset_unix'))
            except httpx.HTTPError as exc:
                row['error'] = type(exc).__name__
            rows.append(row)
    return rows
