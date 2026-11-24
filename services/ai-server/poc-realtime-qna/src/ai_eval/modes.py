"""Round modes: 실전(real, default) · 커스텀(custom judge personas) · 연습(practice, one section).

Everything mode-specific lives here so rounds.py only needs a few hooks:

* `prepare_round(analysis, options)` validates the start options and returns the keys stored on the round state
  (`mode`, `persona_settings`, `persona_voices`, `practice`). A missing mode means 실전, so old rounds keep working.
* `filter_questions(questions, mode_state)` restricts the pool to one section for 연습 모드.
* `decorate_turn(state, turn)` adds `spoken_text` (the question as the custom persona says it). `turn['text']`
  stays the original question, so judgment and scoring inputs are identical across modes (scores comparable).
* `persona_tts_instructions(base, persona)` is the single persona → TTS-instruction mapping. It is deliberately
  one small pure function so a different format (e.g. drama-script stage directions) can replace it later.
* `speech_item` / `turn_speech` give the TTS prefetcher the same text/voice/instructions the browser will ask for.
"""
from __future__ import annotations

import copy
import hashlib
import threading
from collections import OrderedDict
from typing import Any

# Two user-facing modes: 실전 and 연습. 'custom' stays as an internal key (연습 모드 · 전체 질문 + 심사위원 설정) so
# rounds started before the rename keep working; the persona editor now lives inside 연습 모드.
MODES = {'real': '실전 모드', 'custom': '연습 모드', 'practice': '연습 모드'}
DEFAULT_MODE = 'real'

GENDERS = {'male': '남성', 'female': '여성'}
SENIORITIES = ('사원', '대리', '과장', '차장', '부장', '임원')
DEPARTMENTS = ('기술', '사업', '품질', '운영', '구매', '경영기획')
ATTITUDES = {'friendly': '우호', 'neutral': '중립', 'hostile': '비우호'}
# 직책(심사위원 설정 화면의 '직책' 열). seniority(직급)와 별개인 선택 항목.
# v6 시안(11.24): 실무진 · 팀장 · 임원 · 대학교수(조직 BE 032 시드와 같음). v5의 'C-level'은 옛 직책으로 계속 받는다.
ROLES = ('실무진', '팀장', '임원', '대학교수')
# 11.16~11.18 시안 직책: 이미 저장된 구성·회차를 읽고 고칠 수 있게 계속 받는다(새로 고를 수는 없음).
LEGACY_ROLES = ('발주기관 담당자', '업계 전문가', '연구기관 연구원', '대학 교수', 'C-level')
ALL_ROLES = ROLES + LEGACY_ROLES
# 세부 분야(11.18 시안 심사위원 설정의 '세부 분야' 열). 분야(위원 이름의 기술·보안…)별 선택지, 모르는 분야는 '일반'.
SPECIALTY_OPTIONS = {
    '기술': ('아키텍처', '데이터', 'AI · 분석', '소프트웨어 개발', '품질 · 테스트'),
    '인프라': ('클라우드', '네트워크', '서버 · 스토리지', '운영 자동화'),
    '보안': ('정보보호 관리', '개인정보', '네트워크 보안', '인증 · 접근통제'),
    '재무': ('사업비 산정', '원가 · 예산', '투자 효과'),
    '사업관리': ('일정 관리', '위험 관리', '품질 관리', '조직 · 인력'),
    '운영': ('유지보수', '서비스 운영', '교육 · 이관', '장애 대응'),
    '도메인': ('정책 · 제도', '업무 프로세스', '현장 적용'),
}
SPECIALTIES = tuple(dict.fromkeys([value for values in SPECIALTY_OPTIONS.values() for value in values] + ['일반']))
PERSONA_FIELDS = ('gender', 'seniority', 'department', 'attitude', 'role', 'specialty')

# OpenAI TTS voices grouped by how they are usually perceived. The analysis-time defaults
# (web_demo.JUDGE_VOICES: J1 cedar, J2 marin, J3 ash, J4 coral, J5 sage) are kept unless the user picks a gender
# that the default voice does not match.
MALE_VOICES = ('cedar', 'ash', 'echo', 'onyx', 'ballad')
FEMALE_VOICES = ('marin', 'coral', 'sage', 'shimmer', 'nova')
VOICE_GENDER = {**{v: 'male' for v in MALE_VOICES}, **{v: 'female' for v in FEMALE_VOICES}}
FALLBACK_DEFAULT_VOICES = {'J1': 'cedar', 'J2': 'marin', 'J3': 'ash', 'J4': 'coral', 'J5': 'sage'}

# Short, polite lead-ins that set the attitude of a question without changing what is asked.
LEAD_INS = {
    'friendly': ('좋은 설명 감사합니다. ', '발표 잘 들었습니다. ', '흥미롭게 들었습니다. 하나만 더 여쭤볼게요. '),
    'hostile': ('솔직히 잘 납득이 되지 않는데요, ', '그 부분은 짚고 넘어가야겠습니다. ', '근거가 충분해 보이지 않는데요, '),
    'neutral': ('',),
}


# 우호도가 꼬리 질문 수를 바꾼다(말투만이 아니라 동작). 판정(complete/incomplete) 입력은 모든 모드에서 같게 두고
# (점수 비교 가능), 불완전한 답변 뒤에 그 위원이 낼 수 있는 꼬리 질문 수만 위원별로 제한한다.
#   per_answer: 불완전한 답변 하나에 붙는 꼬리 질문 수 상한
#   per_thread: 원 질문 하나(그 꼬리 질문의 꼬리까지 포함)에 쌓일 수 있는 꼬리 질문 총수 상한(None = 제한 없음)
# 우호도를 정하지 않은 회차(심사위원 설정 없는 예전 실전 등)는 예전 동작 그대로(답변당 3개, 총수 제한 없음).
FOLLOWUP_POLICY = {
    'friendly': {'per_answer': 1, 'per_thread': 1},
    'neutral': {'per_answer': 2, 'per_thread': 2},
    'hostile': {'per_answer': 3, 'per_thread': 4},
}
DEFAULT_FOLLOWUP_POLICY = {'per_answer': 3, 'per_thread': None}


def followup_policy(state: dict | None, judge_key: str | None) -> dict:
    """Follow-up limits for the asking judge of this round (by the attitude set in 심사위원 설정)."""
    attitude = persona_for(state or {}, judge_key).get('attitude')
    return dict(FOLLOWUP_POLICY.get(attitude, DEFAULT_FOLLOWUP_POLICY))


def followup_budget(state: dict, current: dict, root_id: str) -> int:
    """How many follow-ups may still be generated for an incomplete answer to `current` (0 = none, skip the LLM).
    Counts the follow-ups already generated in this question's thread against the per-thread limit."""
    policy = followup_policy(state, current.get('asker'))
    allowed = policy['per_answer']
    if policy['per_thread'] is not None:
        existing = sum(1 for item in state.get('questions') or []
                       if item.get('origin') == 'DYNAMIC' and item.get('parent_question_id') == root_id)
        allowed = min(allowed, policy['per_thread'] - existing)
    return max(0, allowed)


def default_voices() -> dict[str, str]:
    try:
        from ..web_demo import JUDGE_VOICES  # lazy: web_demo imports the rounds router, which imports this module
        return dict(JUDGE_VOICES)
    except Exception:  # pragma: no cover - web_demo not importable in a bare test environment
        return dict(FALLBACK_DEFAULT_VOICES)


# ---------------------------------------------------------------- options → round state

def normalize_mode(value: Any) -> str:
    mode = str(value or '').strip().lower() or DEFAULT_MODE
    if mode not in MODES:
        raise ValueError('알 수 없는 연습 모드입니다.')
    return mode


def normalize_persona_settings(raw: Any, judge_keys: list[str]) -> dict[str, dict[str, str]]:
    """{judge_key: {gender?, seniority?, department?, attitude?}}. Empty choices are dropped (default persona)."""
    if raw in (None, '', {}):
        return {}
    if not isinstance(raw, dict):
        raise ValueError('심사위원 설정 형식이 올바르지 않습니다.')
    allowed = {'gender': set(GENDERS), 'seniority': set(SENIORITIES), 'department': set(DEPARTMENTS),
               'attitude': set(ATTITUDES), 'role': set(ALL_ROLES), 'specialty': set(SPECIALTIES)}
    result: dict[str, dict[str, str]] = {}
    for judge_key, choice in raw.items():
        if judge_key not in judge_keys:
            raise ValueError(f'알 수 없는 심사위원입니다: {judge_key}')
        if choice in (None, ''):
            continue
        if not isinstance(choice, dict):
            raise ValueError('심사위원 설정 형식이 올바르지 않습니다.')
        clean = {}
        for field in PERSONA_FIELDS:
            value = str(choice.get(field) or '').strip()
            if not value:
                continue
            if value not in allowed[field]:
                raise ValueError(f'{judge_key}의 설정값이 올바르지 않습니다: {value}')
            clean[field] = value
        if clean:
            result[judge_key] = clean
    return result


def assign_voices(settings: dict[str, dict[str, str]], defaults: dict[str, str],
                  judge_keys: list[str] | None = None) -> dict[str, str]:
    """Voice per judge. Keeps the default voice when it already fits the chosen gender; otherwise takes the first
    voice of that gender not used by another judge (so the five seats stay distinguishable)."""
    keys = list(judge_keys or defaults.keys())
    voices = {key: defaults.get(key, FALLBACK_DEFAULT_VOICES.get(key, 'marin')) for key in keys}
    for key in keys:
        gender = (settings.get(key) or {}).get('gender')
        if not gender or VOICE_GENDER.get(voices[key]) == gender:
            continue
        pool = MALE_VOICES if gender == 'male' else FEMALE_VOICES
        used = {voices[other] for other in keys if other != key}
        voices[key] = next((voice for voice in pool if voice not in used), pool[0])
    return voices


def sections(analysis: dict) -> list[dict]:
    """Practice sections = the analysis' RFP evaluation items, with how many grounded questions each has."""
    judges = {j.get('key'): j for j in analysis.get('judges') or [] if isinstance(j, dict)}
    counts: dict[str, int] = {}
    for question in analysis.get('questions') or []:
        if isinstance(question, dict) and question.get('item_key') and _grounded(question):
            counts[question['item_key']] = counts.get(question['item_key'], 0) + 1
    result = []
    for item in analysis.get('evaluation_items') or []:
        if not isinstance(item, dict) or not item.get('key'):
            continue
        judge = judges.get(item.get('judge_key')) or {}
        result.append({'key': item['key'], 'name': item.get('name') or item['key'], 'points': item.get('points'),
                       'judge_key': item.get('judge_key'), 'judge_name': judge.get('name'),
                       'question_count': counts.get(item['key'], 0)})
    return result


def _asked_by(question: dict, keys: list[str]) -> bool:
    """Analysis question asked by one of `keys` (its asker, else its first expert role — same rule as the pool)."""
    asker = question.get('asker')
    if asker in keys:
        return True
    experts = [k for k in question.get('expert_roles') or [] if k]
    return not asker and bool(experts) and experts[0] in keys


def _grounded(question: dict) -> bool:
    return any(isinstance(ref, dict) and str(ref.get('quote') or '').strip() for ref in question.get('evidence_refs') or [])


def _picked_keys(analysis: dict, judges: list[dict], raw) -> list[str]:
    """고른 위원 키(분석 순서). 비었거나 근거 있는 질문이 하나도 없으면 ValueError."""
    if not isinstance(raw, (list, tuple)):
        raise ValueError('심사위원 선택 형식이 올바르지 않습니다.')
    wanted = {str(k) for k in raw}
    keys = [j['key'] for j in judges if j['key'] in wanted]
    if not keys:
        raise ValueError('연습할 심사위원을 골라 주세요.')
    if not any(isinstance(q, dict) and _asked_by(q, keys) and _grounded(q) for q in analysis.get('questions') or []):
        raise ValueError('고른 심사위원에게 근거가 있는 질문이 없어 연습할 수 없습니다.')
    return keys


def prepare_round(analysis: dict, options: dict | None) -> dict:
    """Validated mode keys for a new round state. Raises ValueError (→ 422) for bad input."""
    options = options or {}
    mode = normalize_mode(options.get('mode'))
    judges = [j for j in analysis.get('judges') or [] if isinstance(j, dict) and j.get('key')]
    judge_keys = [j['key'] for j in judges]
    state: dict[str, Any] = {'mode': mode}
    # 심사위원 설정(personas)은 연습·실전 모두에 적용된다(11.16 시안: 회차마다 심사위원을 설정한 뒤 모드를 고름).
    if mode == 'custom' or (mode in ('practice', 'real') and options.get('personas')):
        settings = normalize_persona_settings(options.get('personas'), judge_keys)
        state['persona_settings'] = settings
        state['persona_voices'] = assign_voices(settings, default_voices(), judge_keys)
    if mode in ('real', 'custom') and options.get('judge_keys'):
        # 심사위원 설정에서 위원을 뺀 경우(11.18 시안 '이 위원 빼기'): 남은 위원만 앉고 그 위원의 질문만 출제
        keys = _picked_keys(analysis, judges, options.get('judge_keys'))
        if len(keys) < len(judge_keys):
            state['seated'] = keys
        return state
    if mode == 'practice' and options.get('judge_keys'):
        # 연습 모드 · 일부 위원만: 고른 위원의 질문만 출제
        keys = _picked_keys(analysis, judges, options.get('judge_keys'))
        picked = [j for j in judges if j['key'] in keys]
        state['practice'] = {'judge_keys': keys, 'section_name': ' · '.join(j.get('name') or j['key'] for j in picked),
                             'kind': 'voice'}
        return state
    if mode == 'practice':
        key = str(options.get('section_key') or '').strip()
        section = next((item for item in sections(analysis) if item['key'] == key), None)
        if section is None:
            raise ValueError('연습할 부문을 선택해 주세요.')
        if not section['question_count']:
            raise ValueError('이 부문에는 근거가 있는 질문이 없어 음성 연습을 할 수 없습니다.')
        state['practice'] = {'section_key': section['key'], 'section_name': section['name'], 'kind': 'voice'}
    return state


def filter_questions(questions: list[dict], mode_state: dict) -> list[dict]:
    if mode_state.get('seated'):
        seated = set(mode_state['seated'])
        return [item for item in questions if item.get('asker') in seated]
    practice = mode_state.get('practice') or {}
    if mode_state.get('mode') == 'practice' and practice.get('judge_keys'):
        keys = set(practice['judge_keys'])
        return [item for item in questions if item.get('asker') in keys]
    if mode_state.get('mode') != 'practice' or not practice.get('section_key'):
        return questions
    return [item for item in questions if item.get('item_key') == practice['section_key']]


# ---------------------------------------------------------------- persona → wording / TTS

def _has_personas(state: dict | None) -> bool:
    return (state or {}).get('mode') in ('custom', 'practice', 'real') and 'persona_settings' in (state or {})


def persona_for(state: dict, judge_key: str | None) -> dict[str, str]:
    if not _has_personas(state) or not judge_key:
        return {}
    return dict((state.get('persona_settings') or {}).get(judge_key) or {})


def persona_label(persona: dict[str, str]) -> str:
    parts = []
    if persona.get('specialty'):
        parts.append(persona['specialty'])
    if persona.get('role'):
        parts.append(persona['role'])
    if persona.get('seniority'):
        parts.append(persona['seniority'])
    if persona.get('department'):
        parts.append(f"{persona['department']} 부서")
    if persona.get('attitude'):
        parts.append(ATTITUDES[persona['attitude']])
    if persona.get('gender'):
        parts.append(GENDERS[persona['gender']])
    return ' · '.join(parts) or '기본 설정'


def _pick(options: tuple[str, ...], seed: str) -> str:
    digest = hashlib.sha1(seed.encode('utf-8')).digest()
    return options[digest[0] % len(options)]


def spoken_text(question_text: str, persona: dict[str, str], seed: str = '') -> str:
    """The question as this persona says it. Deterministic (seeded) so prefetch and playback produce the same text.
    Only a short lead-in is added; the question itself is never rewritten."""
    text = str(question_text or '').strip()
    attitude = persona.get('attitude')
    if not text or attitude not in LEAD_INS:
        return text
    lead = _pick(LEAD_INS[attitude], f'{seed}:{attitude}')
    if lead and text.startswith(lead.strip().rstrip(',.')):
        return text
    return f'{lead}{text}' if lead else text


def persona_tts_instructions(base: str, persona: dict[str, str]) -> str:
    """Single persona → TTS-instruction mapping (swappable). Hostile stays polite: never insulting or abusive."""
    if not persona:
        return base
    lines = [base.strip()]
    attitude = persona.get('attitude')
    if attitude == 'friendly':
        lines.append('Attitude: warm and encouraging. Sound genuinely interested, smile slightly in the voice, '
                     'and keep a supportive, relaxed pace.')
    elif attitude == 'hostile':
        lines.append('Attitude: cool, skeptical and pressing. Speak crisply with little warmth, slight emphasis on '
                     'doubtful points and a firm ending, as if demanding concrete evidence. Stay polite and '
                     'professional at all times: no sarcasm, insults, shouting or aggression.')
    elif attitude == 'neutral':
        lines.append('Attitude: neutral and matter-of-fact, neither warm nor cold.')
    seniority = persona.get('seniority')
    if seniority == '임원':
        lines.append('You are a senior executive: slower, weighty and authoritative delivery.')
    elif seniority in ('부장', '차장'):
        lines.append('You are a senior manager: confident, steady delivery.')
    elif seniority in ('사원', '대리'):
        lines.append('You are a junior staff member: polite, careful and slightly brisk delivery.')
    elif seniority == '과장':
        lines.append('You are a mid-level manager: practical, businesslike delivery.')
    if persona.get('department'):
        lines.append(f"You represent the {persona['department']} department; stress the terms that matter to it.")
    role = persona.get('role')
    if role == '실무진':
        lines.append('You are a hands-on practitioner: ask concrete questions about how the work actually gets done.')
    elif role == '팀장':
        lines.append('You are a team lead: check schedules, staffing and how risks will be managed.')
    elif role in ('임원', 'C-level'):
        lines.append('You are a C-level executive: focus on business value, cost and accountability; brief and decisive.')
    elif role == '대학교수':
        lines.append('You are a university professor: measured, analytical questions about logic and rigor.')
    elif role == '발주기관 담당자':
        lines.append('You are the client agency official: focus on requirements, budget and accountability.')
    elif role == '업계 전문가':
        lines.append('You are an industry expert: probe technical feasibility and real-world delivery.')
    elif role == '연구기관 연구원':
        lines.append('You are a research institute researcher: ask for evidence, data and methodology.')
    elif role == '대학 교수':
        lines.append('You are a university professor: measured, analytical questions about logic and rigor.')
    return ' '.join(lines)


def voice_for(state: dict, judge_key: str | None) -> str | None:
    if not _has_personas(state) or not judge_key:
        return None
    return (state.get('persona_voices') or {}).get(judge_key)


def resolve_tts(state: dict, judge_key: str | None, base_instructions: str) -> tuple[str, str] | None:
    """(voice, instructions) for a custom round's judge, None for every other round (default TTS)."""
    voice = voice_for(state, judge_key)
    persona = persona_for(state, judge_key)
    if not voice and not persona:
        return None
    return (voice or default_voices().get(judge_key or '', 'marin'),
            persona_tts_instructions(base_instructions, persona))


def decorate_turn(state: dict, turn: dict) -> None:
    persona = persona_for(state, turn.get('judge_key'))
    if persona:
        turn['spoken_text'] = spoken_text(turn.get('text') or '', persona, seed=str(turn.get('question_id') or ''))


# ---------------------------------------------------------------- per-round lookups for the TTS prefetcher

_mode_cache: OrderedDict[str, dict] = OrderedDict()
_mode_guard = threading.Lock()
_MODE_KEYS = ('mode', 'persona_settings', 'persona_voices', 'practice')


def remember(round_id: str, state: dict) -> dict:
    info = {key: copy.deepcopy(state.get(key)) for key in _MODE_KEYS if state.get(key) is not None}
    info.setdefault('mode', DEFAULT_MODE)
    with _mode_guard:
        _mode_cache[round_id] = info
        _mode_cache.move_to_end(round_id)
        while len(_mode_cache) > 256:
            _mode_cache.popitem(last=False)
    return info


def mode_state(round_id: str | None, owner: str | None = None, *, check_owner: bool = False) -> dict:
    """Mode keys of a round (cached). `check_owner=True` re-reads with the owner filter (HTTP requests)."""
    if not round_id:
        return {'mode': DEFAULT_MODE}
    if not check_owner:
        with _mode_guard:
            cached = _mode_cache.get(round_id)
        if cached is not None:
            return cached
    from .rounds import get_round  # lazy: rounds imports this module
    row = get_round(round_id, owner)
    if row is None:
        return {'mode': DEFAULT_MODE, 'missing': True}
    return remember(round_id, row['state'])


def _base_instructions() -> str:
    try:
        from ..web_demo import _JUDGE_TTS_INSTRUCTIONS
        return _JUDGE_TTS_INSTRUCTIONS
    except Exception:  # pragma: no cover
        return ''


def speech_item(round_id: str | None, question_text: str, judge_key: str | None, seed: str = '') -> tuple:
    """(text, judge_key, tts) exactly as playback will request it; tts is (voice, instructions) or None."""
    state = mode_state(round_id) if round_id else {'mode': DEFAULT_MODE}
    persona = persona_for(state, judge_key)
    text = spoken_text(question_text, persona, seed) if persona else question_text
    return (text, judge_key, resolve_tts(state, judge_key, _base_instructions()))


def turn_speech(round_id: str | None, turn: dict) -> tuple:
    state = mode_state(round_id) if round_id else {'mode': DEFAULT_MODE}
    text = turn.get('spoken_text') or turn.get('text')
    return (text, turn.get('judge_key'), resolve_tts(state, turn.get('judge_key'), _base_instructions()))


# ---------------------------------------------------------------- public views

def public_mode(state: dict) -> dict:
    """Mode summary for the report and the round snapshot. Old rounds (no `mode`) are 실전."""
    mode = (state or {}).get('mode') or DEFAULT_MODE
    result: dict[str, Any] = {'mode': mode, 'mode_label': MODES.get(mode, MODES[DEFAULT_MODE])}
    if _has_personas(state):
        settings = state.get('persona_settings') or {}
        voices = state.get('persona_voices') or {}
        result['personas'] = [
            {'judge_key': judge['key'], 'judge_name': judge.get('name'), 'customized': judge['key'] in settings,
             **(settings.get(judge['key']) or {}), 'label': persona_label(settings.get(judge['key']) or {}),
             'voice': voices.get(judge['key'])}
            for judge in state.get('judges') or [] if isinstance(judge, dict) and judge.get('key')]
    if state.get('seated'):
        result['seated'] = list(state['seated'])
    if mode == 'practice':
        result['practice'] = copy.deepcopy(state.get('practice') or {})
    return result


def options_catalog() -> dict:
    return {'modes': [{'key': k, 'label': v} for k, v in MODES.items() if k != 'custom'],
            'genders': [{'key': k, 'label': v} for k, v in GENDERS.items()],
            'seniorities': list(SENIORITIES), 'departments': list(DEPARTMENTS),
            'attitudes': [{'key': k, 'label': v} for k, v in ATTITUDES.items()], 'roles': list(ROLES),
            'voices': {'male': list(MALE_VOICES), 'female': list(FEMALE_VOICES)}}
