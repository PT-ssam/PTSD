"""Deepgram Nova-3 STT(11/26 팀 결정): 세션 답변 실시간 전사(스트리밍) + 파일 전사(REST).

근거: 이준영 STT 비교 실험(PTSS_AWS_Test, 녹음 24개 × 16조건 × 2엔진 = 768건, docs/stt/deepgram-nova3.md)
  - Nova-3 실시간 + 도메인 keyterm(사전1, 49개): 문자 일치 93.8%, 전문용어 66/91, 발화 끝→최종 0.24초(중앙값)
  - Whisper small(로컬 CPU) 같은 조건: 89.4%, 56/91, 4.6초
  - 일반 외래어까지 넣은 사전2(77개)는 용어 적중이 오히려 떨어졌고(57/91), 후처리 교정은 거의 효과가 없었다.
  → keyterm 은 제안 용어 사전의 약어 · 요구사항 ID · 고유 복합어만 넣고 숫자 용어와 일반어는 뺀다.

12/01 두 갈래(PTSS_Nova16_Report, 녹음 24개 × 16조건):
  ① 실시간(판단용) = 03번: 스트리밍 + 문서 keyterm 49개 + 후처리 OFF. 단문/2분/5분 일치율 82.71/95.95/95.71%,
     표시 지연 중앙값 0.38/0.39/1.08초. 세션 시작 때 제안 용어 사전을 한 번 읽어 스트림마다 넘긴다.
  ② 정확도(보고서용) = 11번: 턴이 끝난 뒤 WAV 를 REST 로 + 문서 keyterm + 후처리 OFF. 86.75/98.01/97.29%,
     전문용어 82/91. 15번(문서+HiKE 77개, 81/91)은 PTSSAM_DEEPGRAM_FINAL_EXTRA_KEYTERMS 로 켤 수 있다.

환경 변수
  DEEPGRAM_API_KEY                   키(사용자가 Secret/.env 에 직접 넣는다. 코드·로그에 남기지 않는다)
  PTSSAM_DEEPGRAM_MODEL              기본 nova-3
  PTSSAM_DEEPGRAM_LANGUAGE           기본 ko
  PTSSAM_DEEPGRAM_STREAM             on(기본)|off. off 면 턴이 끝난 뒤 REST 로 한 번에 전사한다
  PTSSAM_DEEPGRAM_ENDPOINTING_MS     스트리밍 구간 확정 무음(기본 300, 실험값)
  PTSSAM_DEEPGRAM_KEYTERMS_MAX       keyterm 상한(기본 50. Deepgram 한도는 요청당 약 500토큰)
  PTSSAM_STT_KEYTERMS                모든 세션에 더할 keyterm(쉼표 구분)
  PTSSAM_DEEPGRAM_FINAL_TIMEOUT_SEC  턴 종료 후 최종 결과 대기 상한(기본 5초). 넘기면 REST → 대체 엔진
  PTSSAM_DEEPGRAM_FINAL_EXTRA_KEYTERMS  ②(보고서용 REST)에만 더할 일반 용어(쉼표 구분, 기본 없음 = 11번).
                                     HiKE 28개를 넣으면 15번 조건. 스트리밍(①)에는 들어가지 않는다
  PTSSAM_DEEPGRAM_FINAL_EXTRA_MAX    위 추가 용어 상한(기본 30)
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import Awaitable, Callable, Iterable, Sequence
from urllib.parse import urlencode

logger = logging.getLogger('ptssam.deepgram')

REST_URL = 'https://api.deepgram.com/v1/listen'
WS_URL = 'wss://api.deepgram.com/v1/listen'
RATE = 16000


class DeepgramError(RuntimeError):
    pass


def api_key() -> str:
    return (os.environ.get('DEEPGRAM_API_KEY') or '').strip()


def configured() -> bool:
    return bool(api_key())


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def streaming_enabled() -> bool:
    return os.environ.get('PTSSAM_DEEPGRAM_STREAM', 'on').strip().lower() not in ('0', 'off', 'false', 'no')


def select_keyterms(terms: Iterable[str] = (), *, limit: int | None = None) -> list[str]:
    """제안 용어 사전 → keyterm. 고정 용어(PTSSAM_STT_KEYTERMS) 먼저, 그다음 약어 · ID, 그다음 복합어. 숫자 용어는 뺀다."""
    from .term_dictionary import term_kind
    limit = limit if limit is not None else _int_env('PTSSAM_DEEPGRAM_KEYTERMS_MAX', 50)
    fixed = [t.strip() for t in os.environ.get('PTSSAM_STT_KEYTERMS', '').split(',') if t.strip()]
    ranked: list[tuple[int, int, str]] = []
    for index, term in enumerate(terms or ()):
        term = (term or '').strip()
        if not term or len(term) > 40:
            continue
        kind = term_kind(term)
        if kind == 'number' or any(ch.isdigit() for ch in term) and kind not in ('id', 'acronym'):
            continue                                    # 실험·용어 사전 모두 숫자 힌트가 전사 수치를 바꿨다
        ranked.append((0 if kind in ('id', 'acronym') else 1, index, term))
    out: list[str] = []
    seen: set[str] = set()
    for term in [*fixed, *(t for _, _, t in sorted(ranked))]:
        key = term.casefold()
        if key not in seen:
            seen.add(key)
            out.append(term)
        if len(out) >= limit:
            break
    return out


def final_keyterms(terms: Iterable[str] = ()) -> list[str]:
    """②(보고서용 REST) keyterm: 스트리밍과 같은 문서 용어(select_keyterms) 뒤에 PTSSAM_DEEPGRAM_FINAL_EXTRA_KEYTERMS 를
    붙인다. 기본은 추가 용어가 없어 11번 조건과 같다."""
    base = select_keyterms(terms)
    extra = [t.strip() for t in os.environ.get('PTSSAM_DEEPGRAM_FINAL_EXTRA_KEYTERMS', '').split(',') if t.strip()]
    seen = {t.casefold() for t in base}
    added: list[str] = []
    for term in extra:
        if term.casefold() not in seen:
            seen.add(term.casefold())
            added.append(term)
        if len(added) >= _int_env('PTSSAM_DEEPGRAM_FINAL_EXTRA_MAX', 30):
            break
    return base + added


def params(keyterms: Sequence[str] = (), *, stream: bool) -> list[tuple[str, object]]:
    items: list[tuple[str, object]] = [
        ('model', os.environ.get('PTSSAM_DEEPGRAM_MODEL', 'nova-3').strip() or 'nova-3'),
        ('language', os.environ.get('PTSSAM_DEEPGRAM_LANGUAGE', 'ko').strip() or 'ko'),
        ('punctuate', 'true'), ('smart_format', 'false'),
        *[('keyterm', term) for term in keyterms],
    ]
    if stream:
        items += [('encoding', 'linear16'), ('sample_rate', RATE), ('channels', 1), ('interim_results', 'true'),
                  ('endpointing', _int_env('PTSSAM_DEEPGRAM_ENDPOINTING_MS', 300))]
    return items


def _transcript(payload: dict) -> str:
    try:
        return (payload['results']['channels'][0]['alternatives'][0].get('transcript') or '').strip()
    except (KeyError, IndexError, TypeError):
        return ''


def sniff_content_type(audio: bytes) -> str:
    head = audio[:12]
    if head.startswith(b'RIFF'):
        return 'audio/wav'
    if head.startswith(b'\x1aE\xdf\xa3'):
        return 'audio/webm'
    if head.startswith(b'OggS'):
        return 'audio/ogg'
    if head.startswith(b'ID3') or head[:2] in (b'\xff\xfb', b'\xff\xf3', b'\xff\xf2'):
        return 'audio/mpeg'
    if head[4:8] == b'ftyp':
        return 'audio/mp4'
    return 'audio/*'


def model_versions(metadata: dict | None) -> list[str]:
    """응답 metadata.model_info 의 모델 빌드(예: 2026-08-04.771). 스트리밍과 REST 빌드가 다를 수 있어 전사와 함께 남긴다."""
    info = (metadata or {}).get('model_info') or {}
    return sorted({str(item.get('version')) for item in info.values() if isinstance(item, dict) and item.get('version')})


def transcribe_bytes(audio: bytes, keyterms: Sequence[str] = (), *, content_type: str = 'audio/wav',
                     timeout: float = 60.0) -> str:
    """파일 전사(REST). wav·webm·mp3 등 컨테이너는 Deepgram 이 알아서 읽는다."""
    return transcribe_bytes_detailed(audio, keyterms, content_type=content_type, timeout=timeout)['text']


def transcribe_bytes_detailed(audio: bytes, keyterms: Sequence[str] = (), *, content_type: str = 'audio/wav',
                              timeout: float = 60.0) -> dict:
    """transcribe_bytes + 기록용 정보: {text, model_versions, request_id, stt_ms, keyterms}."""
    key = api_key()
    if not key:
        raise DeepgramError('DEEPGRAM_API_KEY is not set')
    import httpx
    started = time.perf_counter()
    try:
        response = httpx.post(f'{REST_URL}?{urlencode(params(keyterms, stream=False))}', content=audio,
                              headers={'Authorization': f'Token {key}', 'Content-Type': content_type},
                              timeout=timeout)
    except httpx.HTTPError as exc:
        raise DeepgramError(f'Deepgram request failed: {type(exc).__name__}') from exc
    if response.status_code != 200:
        raise DeepgramError(f'Deepgram HTTP {response.status_code}')
    payload = response.json()
    text = _transcript(payload)
    stt_ms = round((time.perf_counter() - started) * 1000)
    logger.info('deepgram rest %d bytes -> %d chars in %dms', len(audio), len(text), stt_ms)
    metadata = payload.get('metadata') if isinstance(payload, dict) else None
    return {'text': text, 'model_versions': model_versions(metadata),
            'request_id': (metadata or {}).get('request_id'), 'stt_ms': stt_ms, 'keyterms': len(keyterms)}


class DeepgramStream:
    """한 답변(턴)의 스트리밍 전사. send() 는 막지 않고, 연결 전 프레임은 모았다가 보낸다.

    finish(): Finalize + CloseStream 을 보내고 확정 구간(is_final)을 시간순으로 이어 붙여 돌려준다.
    실패하면 failed=True 로 두고 예외를 올린다(호출한 쪽이 REST · 대체 엔진으로 다시 전사한다).
    """

    def __init__(self, keyterms: Sequence[str] = (), *,
                 on_partial: Callable[[str], Awaitable[None]] | None = None, connect=None):
        self.keyterms = list(keyterms)
        self.on_partial = on_partial
        self._connect = connect
        self._queue: asyncio.Queue[bytes | None] = asyncio.Queue()
        self._segments: dict[float, str] = {}
        self._metadata: asyncio.Future | None = None
        self._task: asyncio.Task | None = None
        self.failed = False
        self.error: str | None = None
        self.bytes_sent = 0

    def start(self) -> None:
        if self._task is None:
            self._metadata = asyncio.get_running_loop().create_future()
            self._task = asyncio.ensure_future(self._run())

    def send(self, pcm: bytes) -> None:
        if not self.failed and pcm:
            self._queue.put_nowait(bytes(pcm))

    @property
    def text(self) -> str:
        return ' '.join(self._segments[t] for t in sorted(self._segments)).strip()

    @property
    def model_versions(self) -> list[str]:
        """끝난 스트림의 Metadata 에 적힌 모델 빌드(없으면 빈 목록)."""
        meta = self._metadata
        if meta is None or not meta.done() or meta.cancelled() or meta.exception() is not None:
            return []
        return model_versions(meta.result())

    def _fail(self, message: str) -> None:
        self.failed = True
        self.error = message
        if self._metadata is not None and not self._metadata.done():
            self._metadata.set_exception(DeepgramError(message))

    async def _open(self):
        if self._connect is not None:
            return await self._connect(f'{WS_URL}?{urlencode(params(self.keyterms, stream=True))}')
        from websockets.asyncio.client import connect
        return await connect(f'{WS_URL}?{urlencode(params(self.keyterms, stream=True))}',
                             additional_headers={'Authorization': f'Token {api_key()}'},
                             open_timeout=10, close_timeout=5, max_size=8 * 1024 * 1024)

    async def _run(self) -> None:
        try:
            sock = await self._open()
        except Exception as exc:
            self._fail(f'connect failed: {type(exc).__name__}')
            logger.warning('deepgram stream connect failed: %s', type(exc).__name__)
            return
        reader = asyncio.ensure_future(self._read(sock))
        try:
            while True:
                chunk = await self._queue.get()
                if chunk is None:
                    await sock.send(json.dumps({'type': 'Finalize'}))
                    await sock.send(json.dumps({'type': 'CloseStream'}))
                    break
                if reader.done():
                    if not self.failed and self._metadata is not None and not self._metadata.done():
                        self._fail('stream closed early')
                    break
                await asyncio.wait_for(sock.send(chunk), 10)
                self.bytes_sent += len(chunk)
            await asyncio.wait_for(asyncio.shield(reader), _int_env('PTSSAM_DEEPGRAM_FINAL_TIMEOUT_SEC', 5) + 5)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._fail(f'stream failed: {type(exc).__name__}')
        finally:
            if not reader.done():
                reader.cancel()
            try:
                await sock.close()
            except Exception:
                pass
            if self._metadata is not None and not self._metadata.done():
                self._metadata.set_result({})

    async def _read(self, sock) -> None:
        try:
            async for message in sock:
                if isinstance(message, bytes):
                    continue
                entry = json.loads(message)
                kind = entry.get('type')
                if kind == 'Error':
                    self._fail('Deepgram stream error')
                    return
                if kind == 'Metadata':
                    if self._metadata is not None and not self._metadata.done():
                        self._metadata.set_result(entry)
                    return
                if kind != 'Results':
                    continue
                alt = (entry.get('channel') or {}).get('alternatives') or [{}]
                piece = (alt[0].get('transcript') or '').strip()
                if entry.get('is_final') and piece:
                    self._segments[float(entry.get('start') or 0)] = piece
                if self.on_partial is not None and (piece or entry.get('is_final')):
                    shown = self.text if entry.get('is_final') else f'{self.text} {piece}'.strip()
                    if shown:
                        try:
                            await self.on_partial(shown)
                        except Exception:
                            logger.debug('partial callback failed', exc_info=True)
        except Exception as exc:
            if not self.failed:
                self._fail(f'read failed: {type(exc).__name__}')

    async def finish(self, timeout: float | None = None) -> str:
        """턴 종료: 남은 오디오를 보내고 최종 전사를 기다린다."""
        self.start()
        self._queue.put_nowait(None)
        timeout = timeout if timeout is not None else float(_int_env('PTSSAM_DEEPGRAM_FINAL_TIMEOUT_SEC', 5))
        try:
            await asyncio.wait_for(asyncio.shield(self._metadata), timeout)
        except asyncio.TimeoutError:
            self._fail('final timeout')
        if self.failed:
            raise DeepgramError(self.error or 'stream failed')
        return self.text

    async def aclose(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)


def wav_bytes(pcm: bytes, rate: int = RATE) -> bytes:
    """16-bit mono PCM → WAV(REST 전사 입력)."""
    import io
    import wave
    buffer = io.BytesIO()
    with wave.open(buffer, 'wb') as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(pcm)
    return buffer.getvalue()


def transcribe_pcm(pcm: bytes, keyterms: Sequence[str] = ()) -> str:
    """턴 전체 PCM(16 kHz)을 REST 로 전사한다. 0.1초 미만은 빈 문자열."""
    if len(pcm) < RATE // 5:
        return ''
    return transcribe_bytes(wav_bytes(pcm), keyterms)


def open_stream(on_partial: Callable[[str], Awaitable[None]] | None = None,
                keyterms: Sequence[str] | None = None) -> DeepgramStream:
    """턴 하나의 스트리밍 전사를 연다(실행 중인 이벤트 루프 안에서 부른다)."""
    stream = DeepgramStream(select_keyterms() if keyterms is None else keyterms, on_partial=on_partial)
    stream.start()
    return stream
