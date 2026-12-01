"""위원 목소리 배정: 성별 × 나이대(청년 · 중년 · 장년) × 우호도에 맞는 한국어 ElevenLabs 목소리.

예전에는 ElevenLabs 기본 제공(premade) 영어권 목소리(Brian · Lily · Adam …)가 한국어를 읽었다. 유료 플랜 계정의
My Voices 에 추가한 한국어 목소리 목록(KOREAN_VOICES, 참고: 박준형 eleven_tts.py)에서 위원마다 고른다.

나이대
  1) BE 아바타 나이대(age_group: 청년 · 중년 · 장년)가 오면 그것  — BE persona_avatars, 아직 session.start 에 없음
  2) 없으면 직급으로 추정: 임원(C_LEVEL) · 교수 → 장년, 팀장 → 중년, 실무자 → 청년
  BE 가 voice_pack_id(이 목록의 키 또는 ElevenLabs voice_id)를 주면 그대로 쓴다.
고르는 순서(좌석끼리 겹치지 않게): 성별 일치 → 나이대가 가장 가까움 → 우호도가 그 목소리의 원래 말투(native)와 같음
  → 우호도가 허용 목록에 있음 → 목록 순서.
장년 목소리(harry_calm · dembo · eunsung · joy · jian · haemi · sunny)는 12/1 청취로 나이대·말투를 확인했다.
yohan · wisdom 은 중년이지만 '장년'을 함께 적어 장년 공격형 예비로 둔다. 사투리 목소리(dembo 함경 · eunsung · bossoh 경상)도 포함.
ELEVENLABS_KOREAN_VOICES(JSON {key: {id, gender, ages[], attitudes[]}})로 목소리를 더하거나 바꿀 수 있다.
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any

log = logging.getLogger('ptssam.voice')

AGES = ('청년', '중년', '장년')
# attitudes 첫 값 = 원래 말투(native). friendly · neutral · hostile (master_director 와 같은 값)
KOREAN_VOICES: dict[str, dict[str, Any]] = {
    # 남성 · 청년
    'kyunghoon': {'id': 'JsyP5NIpAZhfPw5mwSP0', 'gender': 'MALE', 'ages': ('청년',), 'attitudes': ('neutral',), 'label': 'Kyung Hoon'},
    'saja':      {'id': '73ENO2aN4xtELrDLhdTV', 'gender': 'MALE', 'ages': ('청년',), 'attitudes': ('friendly',), 'label': 'Saja'},
    'yeontaek':  {'id': 'YcKXQhCnoNmbyAdL8Shk', 'gender': 'MALE', 'ages': ('청년',), 'attitudes': ('neutral', 'friendly'), 'label': 'Yeon Taek'},
    'samuel':    {'id': 'ylVIxKEt1B8XFktqOZLM', 'gender': 'MALE', 'ages': ('청년',), 'attitudes': ('hostile', 'neutral'), 'label': 'Samuel'},
    # 남성 · 중년
    'yohan':     {'id': '4JJwo477JUAx3HV0T7n7', 'gender': 'MALE', 'ages': ('중년', '장년'), 'attitudes': ('hostile', 'neutral'), 'label': 'Yohan Koo'},
    'harry':     {'id': 'pb3lVZVjdFWbkhPKlelB', 'gender': 'MALE', 'ages': ('중년',), 'attitudes': ('neutral',), 'label': 'Harry Kim'},
    'theo':      {'id': 'CxErO97xpQgQXYmapDKX', 'gender': 'MALE', 'ages': ('중년',), 'attitudes': ('friendly', 'neutral'), 'label': 'Theo'},
    'wooni':     {'id': 'FQOSIzpkOzaVejfMWbN2', 'gender': 'MALE', 'ages': ('중년',), 'attitudes': ('neutral',), 'label': 'Wooni'},
    'bossoh':    {'id': 'vhTupaNRoRVlrvqhHRzQ', 'gender': 'MALE', 'ages': ('중년',), 'attitudes': ('neutral', 'hostile'), 'label': 'Boss Oh'},
    # 남성 · 장년
    'harry_calm': {'id': '1KNqBv4TutQtzSIACsMC', 'gender': 'MALE', 'ages': ('장년',), 'attitudes': ('neutral',), 'label': 'Harry - Calm Narrator'},
    'dembo':     {'id': 'SWu2lWaUX4JBPKyh7h1p', 'gender': 'MALE', 'ages': ('장년',), 'attitudes': ('hostile',), 'label': 'Dembo Jang'},
    'eunsung':   {'id': 'bd2K7BUn7jTuM1oHMBnW', 'gender': 'MALE', 'ages': ('장년',), 'attitudes': ('friendly', 'neutral'), 'label': 'Eunsung'},
    # 여성 · 청년
    'rosa':      {'id': 'sf8Bpb1IU97NI9BHSMRf', 'gender': 'FEMALE', 'ages': ('청년',), 'attitudes': ('neutral',), 'label': 'Rosa Oh'},
    'kelee':     {'id': '5DWGv3VDkihNUcbvaonB', 'gender': 'FEMALE', 'ages': ('청년',), 'attitudes': ('neutral', 'friendly'), 'label': 'Kelee K'},
    'jiae':      {'id': '3TIJuP53f43TXi08ZJE1', 'gender': 'FEMALE', 'ages': ('청년',), 'attitudes': ('friendly',), 'label': 'Jiae'},
    # 여성 · 중년
    'wisdom':    {'id': 'Pyj2w3lxZ0VMpAJ4CmRu', 'gender': 'FEMALE', 'ages': ('중년', '장년'), 'attitudes': ('hostile', 'neutral'), 'label': 'Wisdom'},
    'selly':     {'id': 'ETPP7D0aZVdEj12Aa7ho', 'gender': 'FEMALE', 'ages': ('중년',), 'attitudes': ('neutral', 'friendly'), 'label': 'Selly Han'},
    'han':       {'id': '8jHHF8rMqMlg8if2mOUe', 'gender': 'FEMALE', 'ages': ('중년',), 'attitudes': ('neutral', 'hostile', 'friendly'), 'label': 'Han'},
    'su':        {'id': 'fucCZkuDBeKO8ZpPNr6N', 'gender': 'FEMALE', 'ages': ('중년', '청년'), 'attitudes': ('friendly', 'hostile'), 'label': 'Su'},
    # 여성 · 장년
    'joy':       {'id': 'l8LvKdZAWSv8LAgdmF9j', 'gender': 'FEMALE', 'ages': ('장년',), 'attitudes': ('hostile', 'neutral'), 'label': 'Joy'},
    'jian':      {'id': 'ah4r1hZOydd3XWlHOm3Y', 'gender': 'FEMALE', 'ages': ('장년',), 'attitudes': ('hostile', 'neutral'), 'label': 'Jian.K'},
    'haemi':     {'id': 'ZjAPD4f11zlnEnZpKDgo', 'gender': 'FEMALE', 'ages': ('장년', '중년'), 'attitudes': ('neutral',), 'label': 'Haemi'},
    'sunny':     {'id': '4p0HBzAAGyju0nYfNntV', 'gender': 'FEMALE', 'ages': ('장년',), 'attitudes': ('friendly',), 'label': 'Sunny'},
}
POSITION_AGE = {'C_LEVEL': '장년', 'PROFESSOR': '장년', 'TEAM_LEAD': '중년', 'PRACTITIONER': '청년'}
AFFINITY_ATTITUDE = {'FRIENDLY': 'friendly', 'NEUTRAL': 'neutral', 'CHALLENGING': 'hostile',
                     'friendly': 'friendly', 'neutral': 'neutral', 'hostile': 'hostile'}
_RANK = {'hostile': 0, 'neutral': 1, 'friendly': 2}


def catalog() -> dict[str, dict[str, Any]]:
    voices = {key: dict(value) for key, value in KOREAN_VOICES.items()}
    raw = (os.environ.get('ELEVENLABS_KOREAN_VOICES') or '').strip()
    if raw:
        try:
            extra = json.loads(raw)
        except ValueError:
            log.warning('ELEVENLABS_KOREAN_VOICES is not valid JSON; using the built-in list')
        else:
            for key, value in (extra.items() if isinstance(extra, dict) else []):
                if isinstance(value, dict) and value.get('id') and str(value.get('gender', '')).upper() in ('MALE', 'FEMALE'):
                    voices[str(key).lower()] = {'id': str(value['id']), 'gender': str(value['gender']).upper(),
                                                'ages': tuple(a for a in value.get('ages') or () if a in AGES) or ('중년',),
                                                'attitudes': tuple(a for a in value.get('attitudes') or () if a in _RANK) or ('neutral',),
                                                'label': str(value.get('label') or key)}
    return voices


def voice_id(key_or_id: str | None) -> str | None:
    """목록 키('yohan') 또는 목록에 있는 voice_id → voice_id. 모르면 None."""
    if not key_or_id:
        return None
    voices = catalog()
    value = str(key_or_id)
    if value.lower() in voices:
        return voices[value.lower()]['id']
    return value if any(v['id'] == value for v in voices.values()) else None


def age_of(profile: dict) -> str:
    age = str(profile.get('ageGroup') or profile.get('age_group') or '').strip()
    if age in AGES:
        return age
    return POSITION_AGE.get(str(profile.get('position') or '').upper(), '중년')


def cast(profiles: dict[str, dict]) -> dict[str, str]:
    """personaId → 목소리 키. profiles: {personaId: {gender, position, affinity, ageGroup?, voicePackId?}}.
    공격형(hostile) 위원 → 우호도가 정해진 위원 → 나머지 순으로 배정한다(공격형 native 목소리가 적어서 먼저 가져가게)."""
    voices = catalog()
    used: set[str] = set()
    out: dict[str, str] = {}
    order = sorted(profiles, key=lambda pid: {'CHALLENGING': 0, 'hostile': 0}.get(
        str((profiles[pid] or {}).get('affinity') or ''), 1 if (profiles[pid] or {}).get('affinity') else 2))
    for pid in order:
        profile = profiles[pid] or {}
        pack = str(profile.get('voicePackId') or profile.get('voice_pack_id') or '').strip()
        if pack and voice_id(pack):
            out[pid] = pack.lower() if pack.lower() in voices else pack
            used.add(out[pid])
            continue
        gender = 'FEMALE' if str(profile.get('gender') or '').upper() == 'FEMALE' else 'MALE'
        age = age_of(profile)
        attitude = AFFINITY_ATTITUDE.get(str(profile.get('affinity') or ''), None)
        pool = [key for key, v in voices.items() if v['gender'] == gender and key not in used] or \
               [key for key, v in voices.items() if v['gender'] == gender]
        order_index = {key: i for i, key in enumerate(voices)}

        def score(key: str) -> tuple:
            v = voices[key]
            age_gap = min(abs(AGES.index(age) - AGES.index(a)) for a in v['ages'])
            return (age_gap,
                    0 if attitude and v['attitudes'][0] == attitude else 1,
                    0 if attitude and attitude in v['attitudes'] else 1,
                    abs(_RANK[v['attitudes'][0]] - _RANK[attitude]) if attitude else 0,
                    0 if v['ages'][0] == age else 1,
                    order_index[key])
        out[pid] = min(pool, key=score)
        used.add(out[pid])
    return {pid: out[pid] for pid in profiles}


OPENAI_FALLBACK = {'MALE': 'cedar', 'FEMALE': 'marin'}


def openai_voice(key: str | None) -> str | None:
    """한국어 목록 키면 같은 성별의 OpenAI 목소리(대체 TTS 용), 아니면 그대로."""
    if not key:
        return key
    v = catalog().get(str(key).lower())
    return OPENAI_FALLBACK[v['gender']] if v else key
