"""마스터 오케스트레이터 — 회차 진행 중 연출(질문 음성 감정 · 속도 · 끼어들기 이벤트).

master_panel.py 가 분석 단계에서 위원을 편성하고 질문 세트를 정한다면, 이 모듈은 같은 마스터가 회차 중에
"누가 · 어떤 감정으로 · 얼마나 빠르게 · 언제 끼어드는지"를 정한다. 판단은 규칙으로(지연 0), 끼어들기 내용만
기존 LLM 판단(rounds.interrupt_check)을 쓴다.

입력
  - 위원 우호도: 회차 설정 persona_settings[위원].attitude (friendly · neutral · hostile, 심사위원 설정에서 옴)
  - 이벤트: QUESTION(본 질문) · FOLLOWUP(꼬리질문) · INTERRUPTION(끼어들기) · BRIDGE
  - 압박 단계: 같은 위원 질문에 '불충분'으로 판정된 답변 수(0 · 1 · 2+). 공격형 위원은 단계마다 감정이 올라간다.
출력(Delivery)
  - mood: ElevenLabs 감정 태그(elevenlabs_tts.MOOD_TAGS, 11/25 v3 실험의 태그를 v4 계열에서도 그대로 쓴다)
  - speed · stability: ElevenLabs voice_settings (끼어들기는 빠르게, 격앙일수록 안정도를 낮춰 감정 폭을 키운다)
    v4 계열은 speed 를 쓰지 않아 보내지 않는다(elevenlabs_tts.supports_speed). speed 는 OpenAI 대체 TTS 말투 지시에는 그대로 반영된다.
  - lead_in: 끼어들기 첫마디("아니, 잠깐만요!" …). 정중한 존댓말은 유지한다(욕설·비하 없음).

감정이 있는 발화는 ELEVENLABS_EMOTION_MODEL(예: eleven_v4_turbo)로, 중립은 ELEVENLABS_MODEL 로 합성한다.
"""
from __future__ import annotations

import os
from dataclasses import asdict, dataclass

ATTITUDES = ('friendly', 'neutral', 'hostile')


@dataclass(frozen=True)
class Delivery:
    event: str
    attitude: str
    mood: str
    speed: float = 1.0
    stability: float = 0.5
    lead_in: str = ''
    level: int = 0

    def as_dict(self) -> dict:
        return asdict(self)

    def voice_settings(self) -> dict:
        return {'stability': self.stability, 'similarity_boost': 0.75, 'speed': self.speed}


# (우호도, 이벤트, 압박 단계) → (mood, speed, stability). 단계는 0 · 1 · 2(이상)
_PLAN = {
    ('friendly', 'QUESTION'): [('warm', 1.0, 0.5), ('warm', 1.0, 0.5), ('firm', 1.0, 0.5)],
    ('friendly', 'FOLLOWUP'): [('warm', 1.0, 0.5), ('firm', 1.0, 0.5), ('firm', 1.0, 0.45)],
    ('friendly', 'INTERRUPTION'): [('firm', 1.08, 0.45)] * 3,
    ('neutral', 'QUESTION'): [('neutral', 1.0, 0.5), ('neutral', 1.0, 0.5), ('firm', 1.0, 0.45)],
    ('neutral', 'FOLLOWUP'): [('firm', 1.0, 0.5), ('firm', 1.03, 0.45), ('skeptical', 1.05, 0.4)],
    ('neutral', 'INTERRUPTION'): [('urgent', 1.12, 0.4)] * 3,
    ('hostile', 'QUESTION'): [('skeptical', 1.0, 0.4), ('skeptical', 1.03, 0.4), ('pressing', 1.05, 0.35)],
    # 공격형은 의심하고 딴지 거는 말투(pressing = [annoyed] + 한숨)가 기본이고, 화(angry)는 불충분한 답변이 2번 이상
    # 쌓인 뒤 말을 끊을 때만 낸다(12/2 v4 Turbo 청취로 결정). 압박 단계는 회차 동안 내려가지 않으므로 꼬리질문에 angry 를
    # 두면 그 뒤 꼬리질문이 계속 화난 말투가 된다 → 드물게 나오는 끼어들기에만 둔다. frustrated 는 어색해서 쓰지 않는다.
    ('hostile', 'FOLLOWUP'): [('pressing', 1.05, 0.35), ('pressing', 1.08, 0.3), ('pressing', 1.1, 0.3)],
    ('hostile', 'INTERRUPTION'): [('pressing', 1.15, 0.3), ('pressing', 1.18, 0.28), ('angry', 1.2, 0.25)],
}
# 끼어들기 첫마디. 압박 단계별로 다르게 둘 때는 (0단계, 1단계, 2단계 이상) 튜플로 적는다(화면 질문 문장에도 붙는다).
_LEAD_INS = {
    ('friendly', 'INTERRUPTION'): '말씀 중에 죄송합니다만, ',
    ('neutral', 'INTERRUPTION'): '잠깐만요, ',
    ('hostile', 'INTERRUPTION'): ('잠깐만요, ', '잠깐만요, ', '아니, 잠깐만요! '),
}
_TURN_EVENT = {'QUESTION': 'QUESTION', 'FOLLOWUP': 'FOLLOWUP', 'INTERRUPTION': 'INTERRUPTION', 'BRIDGE': 'BRIDGE'}


def attitude_of(state: dict | None, judge_key: str | None) -> str:
    settings = (state or {}).get('persona_settings') or {}
    key = judge_key or ''
    persona = settings.get(key) or settings.get(key.split('-')[0]) or {}
    attitude = persona.get('attitude')
    return attitude if attitude in ATTITUDES else 'neutral'


def pressure_level(state: dict | None, judge_key: str | None) -> int:
    """같은 위원이 낸 질문에 '불충분'(complete 아님) 판정이 몇 번 나왔는지 → 0 · 1 · 2."""
    misses = 0
    for turn in (state or {}).get('turns') or []:
        if turn.get('judge_key') != judge_key:
            continue
        judgment = turn.get('judgment') or {}
        status = str(judgment.get('status') or judgment.get('update_status') or '').lower()
        if status and status not in ('complete', 'completed'):
            misses += 1
    return min(misses, 2)


def lead_in_for(attitude: str, event: str, level: int) -> str:
    lead = _LEAD_INS.get((attitude, event), '')
    return lead[min(level, len(lead) - 1)] if isinstance(lead, tuple) else lead


def direct(state: dict | None, *, judge_key: str | None, event: str) -> Delivery:
    """이벤트 하나의 연출. 모르는 이벤트(BRIDGE 등)는 우호도에 맞춘 차분한 본 질문 연출."""
    attitude = attitude_of(state, judge_key)
    level = pressure_level(state, judge_key)
    plan = _PLAN.get((attitude, event)) or _PLAN[(attitude, 'QUESTION')]
    mood, speed, stability = plan[min(level, len(plan) - 1)]
    return Delivery(event=event, attitude=attitude, mood=mood, speed=speed, stability=stability,
                    lead_in=lead_in_for(attitude, event, level), level=level)


def direct_turn(state: dict | None, turn: dict) -> Delivery:
    event = _TURN_EVENT.get(turn.get('kind') or '', 'QUESTION')
    return direct(state, judge_key=turn.get('judge_key'), event=event)


# ---------------------------------------------------------------- 끼어들기 이벤트 판단 시점

# mood → OpenAI gpt-4o-mini-tts instructions. ElevenLabs 를 못 쓸 때(키 없음 · 실패)도 같은 감정을 말투 지시로 낸다.
TTS_BASE = ('You are a member of a Korean public-procurement proposal evaluation committee, asking the presenter a '
            'question in Korean. Pronounce Korean naturally. Stay polite and professional: no insults or shouting.')
MOOD_INSTRUCTIONS = {
    'warm': 'Tone: warm and encouraging, genuinely interested, a slight smile in the voice.',
    'firm': 'Tone: firm, clear and businesslike, with a decisive ending.',
    'neutral': 'Tone: calm, neutral and matter-of-fact.',
    'calm': 'Tone: calm, neutral and matter-of-fact.',
    'skeptical': 'Tone: skeptical and doubtful, slightly questioning, stressing the doubtful point.',
    'pressing': 'Tone: impatient and pressing, slightly annoyed, demanding concrete evidence.',
    'frustrated': 'Tone: audibly frustrated, with a short sigh before the question, still polite.',
    'angry': 'Tone: sharp and tense, clearly displeased and intense, but never rude.',
    'urgent': 'Tone: urgent, cutting in quickly as an interruption.',
}


def tts_instructions(delivery: dict | None) -> str:
    """연출(mood · speed) → OpenAI TTS instructions."""
    delivery = delivery or {}
    lines = [TTS_BASE, MOOD_INSTRUCTIONS.get(str(delivery.get('mood') or 'neutral'), MOOD_INSTRUCTIONS['neutral'])]
    speed = float(delivery.get('speed') or 1.0)
    if speed >= 1.1:
        lines.append('Pace: noticeably faster than normal.')
    elif speed > 1.0:
        lines.append('Pace: slightly faster than normal.')
    return ' '.join(lines)


def _env(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def interruption_ready(state: dict | None, *, elapsed_sec: float, partial_chars: int, checks_done: int) -> bool:
    """LLM 끼어들기 판단을 지금 불러도 되는가(비용·지연 제어). 공격형 위원이 앉아 있으면 더 일찍 본다."""
    if os.environ.get('PTSSAM_INTERRUPTIONS', 'on').strip().lower() in ('off', '0', 'false'):
        return False
    hostile = any((p or {}).get('attitude') == 'hostile' for p in ((state or {}).get('persona_settings') or {}).values())
    min_elapsed = _env('PTSSAM_INTERRUPT_MIN_SEC_HOSTILE', 6) if hostile else _env('PTSSAM_INTERRUPT_MIN_SEC', 9)
    max_checks = int(_env('PTSSAM_INTERRUPT_MAX_CHECKS', 3))
    return elapsed_sec >= min_elapsed and partial_chars >= 40 and checks_done < max_checks
