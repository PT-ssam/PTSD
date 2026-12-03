"""음성 회차 턴 음성 저장(12/01 STT 두 갈래).

턴이 끝나면(끼어들기로 끊긴 턴 포함) 그 턴의 16 kHz 모노 PCM 을 WAV 로 감싸 저장하고, 보고서용 최종 전사(Deepgram REST)를
돌린다. 저장은 답변 경로가 아니라 rounds 의 'stt' 백그라운드 작업에서 한다(세션 지연 없음).

저장 위치
  PTSSAM_TURN_AUDIO_STORE   s3 | local | off. 기본은 PTSSAM_S3_BUCKET 이 있으면 s3, 없으면 local(rounds.audio_root()).
  키                         {PTSSAM_TURN_AUDIO_PREFIX(기본 session-audio)}/{round_id}/{seq:03d}-{turn_id}.wav
                             (S3 는 팀 버킷, IRSA s3-access. local 은 audio_root()/{round_id}/turn-audio/ 아래)
삭제
  회차를 지우면(rounds.delete_round) · 제안을 완전 삭제하면(proposals.purge_proposal) 그 회차 음성도 함께 지운다.
  보존 기간 · 주기 정리는 아직 없다(보안 정책과 함께 따로 넣을 예정).
"""
from __future__ import annotations

import io
import logging
import os
import threading
import wave
from pathlib import Path
from typing import Any

logger = logging.getLogger('ptssam.turn_audio')

WAV_TYPE = 'audio/wav'


def store_kind() -> str:
    raw = os.environ.get('PTSSAM_TURN_AUDIO_STORE', '').strip().lower()
    if raw in ('s3', 'local', 'off'):
        return raw
    from .object_storage import configured_bucket
    return 's3' if configured_bucket() else 'local'


def prefix() -> str:
    return os.environ.get('PTSSAM_TURN_AUDIO_PREFIX', 'session-audio').strip().strip('/') or 'session-audio'


def object_key(round_id: str, seq: int, turn_id: str) -> str:
    return f'{prefix()}/{round_id}/{int(seq):03d}-{turn_id}.wav'


def wav_duration_ms(wav: bytes | None) -> int | None:
    """WAV 헤더에서 실제 재생 길이(ms)를 계산한다. 유효한 WAV가 아니면 None."""
    if not wav:
        return None
    try:
        with wave.open(io.BytesIO(wav), 'rb') as reader:
            rate = reader.getframerate()
            frames = reader.getnframes()
            if frames:
                # Seek directly to the last declared frame to detect truncated uploads.
                reader.setpos(frames - 1)
                if len(reader.readframes(1)) != reader.getnchannels() * reader.getsampwidth():
                    return None
        if rate <= 0 or frames < 0:
            return None
        return int(round(frames * 1000 / rate))
    except Exception:
        return None


def describe(round_id: str, seq: int, turn_id: str, size: int, *, duration_ms: int | None = None) -> dict | None:
    """part.audio 에 넣을 기록(아직 저장 전: status=pending). 저장을 끈 경우 None."""
    kind = store_kind()
    if kind == 'off':
        return None
    meta: dict[str, Any] = {'store': kind, 'key': object_key(round_id, seq, turn_id), 'bytes': int(size),
                            'status': 'pending'}
    if duration_ms is not None and not isinstance(duration_ms, bool) and duration_ms >= 0:
        meta['duration_ms'] = int(duration_ms)
    return meta


# ---------------------------------------------------------------- 저장소

def _local_path(key: str) -> Path:
    from .rounds import audio_root   # lazy: rounds imports this module
    rest = key.split('/', 1)[1] if '/' in key else key          # {round_id}/{name}
    round_id, _, name = rest.partition('/')
    if not round_id or not name or '..' in rest or name.startswith('.'):
        raise ValueError(f'bad turn audio key: {key!r}')
    return audio_root() / round_id / 'turn-audio' / name


_s3_lock = threading.Lock()
_s3: Any = None


def _s3_storage():
    global _s3
    with _s3_lock:
        if _s3 is None:
            from .object_storage import S3Storage
            _s3 = S3Storage()
        return _s3


def save(meta: dict, wav: bytes) -> None:
    if meta['store'] == 's3':
        _s3_storage().put_bytes(meta['key'], wav, WAV_TYPE)
        return
    path = _local_path(meta['key'])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(wav)


def load(meta: dict | None) -> bytes | None:
    if not meta:
        return None
    try:
        if meta['store'] == 's3':
            return _s3_storage().get_bytes(meta['key'])
        path = _local_path(meta['key'])
        return path.read_bytes() if path.is_file() else None
    except Exception:
        logger.warning('could not read turn audio %s', meta.get('key'), exc_info=True)
        return None


def delete(meta: dict) -> None:
    if meta['store'] == 's3':
        _s3_storage().delete_key(meta['key'])
        return
    _local_path(meta['key']).unlink(missing_ok=True)


def delete_round(round_id: str) -> int:
    """회차 삭제: 그 회차의 턴 음성을 모두 지운다(로컬 폴더는 rounds.delete_round 가 지운다). 실패해도 예외를 내지 않는다."""
    if store_kind() != 's3':
        return 0
    try:
        storage = _s3_storage()
        keys = [item['key'] for item in storage.list_objects(f'{prefix()}/{round_id}/')]
        for item in keys:
            storage.delete_key(item)
        return len(keys)
    except Exception:
        logger.warning('could not delete turn audio of round %s', round_id, exc_info=True)
        return 0
