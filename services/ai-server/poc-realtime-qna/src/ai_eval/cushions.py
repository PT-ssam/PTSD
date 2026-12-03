"""질문 쿠션어(질문 앞에 붙는 첫마디)를 고르는 규칙을 한곳에 모은 모듈.

예전에는 modes.LEAD_INS(우호도 말투, 턴을 만들 때)와 master_director._LEAD_INS(끼어들기 첫마디, 보낼 때)가 따로
붙어서 끼어들기에 쿠션어가 겹치고, 후보가 적어 같은 말이 되풀이됐다. 이제 쿠션어는 턴을 만들 때(rounds._add_turn
→ modes.decorate_turn → decorate) 한 번만 정하고 turn['lead_in'] · turn['spoken_text'] 에 남긴다. 화면 · 음성 ·
보고서는 모두 이 값을 그대로 쓴다. turn['text'](원래 질문)는 바꾸지 않으므로 판정 · 채점 입력은 그대로다.

고르는 순서
  1. 상황: 이벤트(본 질문 · 꼬리질문 · 끼어들기) × 위원 우호도 × (본 질문) 그 위원의 첫 질문인가
     × (꼬리질문) 직전 답변 판정(hold · incomplete · no_answer) · 바로 이어지는가 × (끼어들기) 압박 단계(0 · 1 · 2)
     - 꼬리질문은 판정이 비동기라 대개 다른 질문 하나가 지난 뒤에 나온다. 바로 앞 턴이 같은 질문 줄기일 때만 판정에
       맞춘 말("제가 여쭤본 건 그게 아니었는데요,")을 쓰고, 건너뛰고 돌아올 때는 "아까 제가 드린 질문으로 …" 같은
       돌아가기 말을 쓴다(생략하지 않음). 발표를 언급하는 말("발표 잘 들었습니다.")은 회차 초반에만 쓴다
  2. 어울림: 질문 유형(question_type · purpose_type) 조건, 이음새 규칙(쉼표로 이어지는 '~는데요,' · '~면,' 뒤에
     '그럼 · 혹시 · 네 …'로 시작하거나 첫 구절에 '~는데'가 또 나오는 질문은 붙이지 않음), 질문이 이미 같은 말로 시작하면 제외
  3. 반복 제외: 같은 위원이 최근 2번 쓴 말 · 바로 앞 턴의 말은 빼고, 회차에서 덜 쓴 말을 먼저 쓴다
  4. 생략: 실제 심사위원도 매번 쿠션어를 붙이지 않으므로 본 질문 · 바로 이어지는 꼬리질문은 우호도별 비율로 붙이지 않는다
  5. 같은 회차 · 같은 질문 · 같은 이력이면 항상 같은 결과(해시 시드) → TTS 미리 합성(preview)과 실제 재생 문장이 같다

본 질문 · 꼬리질문 쿠션어는 심사위원 설정(persona_settings)이 있는 회차에서만 붙인다(예전 실전 회차는 그대로).
끼어들기는 설정이 없어도 중립 위원 첫마디를 붙인다. LLM 끼어들기 문장이 '잠깐만요,' 등으로 시작하면 그 첫마디는
떼고 여기서 고른 첫마디 하나만 말한다(turn['text']는 원문 그대로).
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass

from .master_director import ATTITUDES, attitude_of, pressure_level

EVENTS = ('QUESTION', 'FOLLOWUP', 'INTERRUPTION')
AFTER = ('hold', 'incomplete', 'no_answer')


@dataclass(frozen=True)
class Cushion:
    text: str                          # 쿠션어(끝 공백 없이). 질문과는 공백 하나로 잇는다
    events: tuple[str, ...]            # QUESTION · FOLLOWUP · INTERRUPTION
    attitudes: tuple[str, ...]         # friendly · neutral · hostile
    first: bool | None = None          # 본 질문: True=그 위원 첫 질문에만, False=두 번째 질문부터, None=무관
    after: tuple[str, ...] = ()        # 꼬리질문: 직전 답변 판정(비우면 무관)
    types: tuple[str, ...] = ()        # 어울리는 question_type · purpose_type(비우면 무관)
    levels: tuple[int, ...] = (0, 1, 2)  # 압박 단계(끼어들기)
    adjacent: bool | None = None       # 꼬리질문: True=원 질문 답변 바로 뒤, False=다른 질문을 건너뛰고 돌아올 때
    early: bool = False                # True=회차 초반(EARLY_TURNS 턴 이내)에만(발표를 언급하는 말)

    @property
    def connective(self) -> bool:
        """'~는데요,' · '~면,' · '~만,' 처럼 뒤 문장과 이어지는 말인가('잠깐만요,' 같은 부름말은 아님)."""
        return bool(_CONNECTIVE_END.search(self.text))


_CONNECTIVE_END = re.compile(r'(?:데요|면|만),$')
# 이어지는 쿠션어 뒤에 오면 어색한 질문 첫머리
_DISCOURSE_START = re.compile(r'^(?:네|예|아|음|자|그럼|그러면|그렇다면|혹시|그런데|근데|그래서|그리고|또)(?=[\s,.!?]|$)')
# 질문 첫 구절의 '~는데' (쿠션어 '~는데요,'와 겹침)
_NDE = re.compile(r'(?:는|은|인|한|던|았|었|셨)데')
# LLM 끼어들기 문장 앞의 첫마디(떼고 여기서 고른 첫마디 하나만 쓴다)
_INTERRUPT_OPENER = re.compile(
    r'^\s*(?:(?:아니\s*[,!.]?\s*)?(?:잠깐만요|잠시만요|잠깐요|잠시만|잠깐)\s*[,.!]?'
    r'|말씀\s*중에\s*(?:죄송(?:합니다만|한데요|하지만)|실례(?:합니다만|지만))\s*[,.]?)\s*')

# 이 턴 수보다 앞(회차 초반)일 때만 early 쿠션어를 쓴다
EARLY_TURNS = 2
# 본 질문 · 바로 이어지는 꼬리질문을 생략하는 비율(%). 끼어들기 · 돌아오는 꼬리질문은 생략하지 않는다
SKIP_PERCENT = {'friendly': 15, 'neutral': 35, 'hostile': 10}

F, N, H = ('friendly',), ('neutral',), ('hostile',)
FN, NH, FNH = ('friendly', 'neutral'), ('neutral', 'hostile'), ('friendly', 'neutral', 'hostile')
Q, FU, INT = ('QUESTION',), ('FOLLOWUP',), ('INTERRUPTION',)

CUSHIONS: tuple[Cushion, ...] = (
    # ---------------------------------------------------------------- 본 질문 · 그 위원의 첫 질문
    Cushion('발표 잘 들었습니다.', Q, F, first=True, early=True),
    Cushion('자료 준비를 많이 하셨네요.', Q, F, first=True, early=True),
    Cushion('저는 궁금했던 점부터 여쭤볼게요.', Q, F, first=True),
    Cushion('먼저 하나 여쭤보겠습니다.', Q, FN, first=True),
    Cushion('질문드리겠습니다.', Q, N, first=True),
    Cushion('먼저 확인하고 싶은 부분이 있습니다.', Q, NH, first=True),
    Cushion('바로 질문드리겠습니다.', Q, H, first=True),
    Cushion('먼저 짚고 넘어갈 부분이 있습니다.', Q, H, first=True),
    Cushion('솔직히 납득이 잘 안 되는 부분이 있는데요,', Q, H, first=True),
    # ---------------------------------------------------------------- 본 질문 · 두 번째 질문부터(주제 전환)
    Cushion('다른 부분도 하나 여쭤볼게요.', Q, F, first=False),
    Cushion('이번에는 조금 다른 내용인데요,', Q, FN, first=False),
    Cushion('하나 더 궁금한 게 있는데요,', Q, F, first=False),
    Cushion('흥미롭게 들었습니다.', Q, F, first=False),
    Cushion('이어서 질문드리겠습니다.', Q, N, first=False),
    Cushion('다른 부분 여쭤보겠습니다.', Q, N, first=False),
    Cushion('다음 질문입니다.', Q, NH, first=False),
    Cushion('다음 문제로 넘어가겠습니다.', Q, H, first=False),
    Cushion('이 부분도 그냥 넘어가기는 어렵겠습니다.', Q, H, first=False),
    Cushion('이것도 확인이 필요해 보이는데요,', Q, H, first=False),
    # 본 질문 · 질문 유형에 맞춘 말(첫 질문 여부 무관)
    Cushion('근거가 충분해 보이지 않는데요,', Q, H, types=('EVIDENCE_REQUEST', 'FACT_CHECK')),
    Cushion('제시하신 수치는 확인을 좀 해야겠습니다.', Q, NH, types=('FACT_CHECK',)),
    Cushion('실제로 가능한지 의문이 드는데요,', Q, H, types=('FEASIBILITY',)),
    Cushion('계획대로 안 됐을 때가 걱정되는데요,', Q, NH, types=('RISK',)),
    Cushion('다른 제안과 뭐가 다른지 잘 모르겠는데요,', Q, H, types=('DIFFERENTIATION',)),
    Cushion('차별점 부분이 궁금했는데요,', Q, F, types=('DIFFERENTIATION',)),
    Cushion('요구사항을 다 맞추셨는지 확인하겠습니다.', Q, NH, types=('REQUIREMENT_CHECK',)),
    # ---------------------------------------------------------------- 꼬리질문 · 바로 이어질 때 · 직전 답변 보류(일부만 충족)
    Cushion('네, 말씀 잘 들었습니다. 하나만 더 여쭤볼게요.', FU, F, after=('hold',), adjacent=True),
    Cushion('좋습니다. 조금만 더 구체적으로 여쭤보면,', FU, F, after=('hold',), adjacent=True),
    Cushion('그렇군요. 하나 더 궁금한 게 있는데요,', FU, F, after=('hold',), adjacent=True),
    Cushion('좋은 답변이네요. 조금 더 여쭤볼게요.', FU, F, after=('hold',), adjacent=True),
    Cushion('말씀하신 것 중에 하나만 더 확인할게요.', FU, FN, after=('hold',), adjacent=True),
    Cushion('그 부분 조금 더 확인하겠습니다.', FU, N, after=('hold',), adjacent=True),
    Cushion('말씀하신 내용에 이어서 여쭤보겠습니다.', FU, N, after=('hold',), adjacent=True),
    Cushion('답변 감사합니다. 이어서 확인하겠습니다.', FU, N, after=('hold',), adjacent=True),
    Cushion('추가로 확인하겠습니다.', FU, NH, after=('hold',), adjacent=True),
    Cushion('말씀은 알겠는데요,', FU, H, after=('hold',), adjacent=True),
    Cushion('그것만으로는 좀 부족해 보입니다.', FU, H, after=('hold',), adjacent=True),
    Cushion('아직 확인이 덜 된 것 같은데요,', FU, H, after=('hold',), adjacent=True),
    Cushion('그 정도로는 확인이 안 됩니다.', FU, H, after=('hold',), adjacent=True),
    Cushion('조금 더 구체적으로 말씀해 주셔야겠는데요,', FU, H, after=('hold',), adjacent=True),
    # 꼬리질문 · 바로 이어질 때 · 직전 답변 미흡
    Cushion('제가 질문을 조금 바꿔서 여쭤보면,', FU, F, after=('incomplete',), adjacent=True),
    Cushion('질문을 조금 더 좁혀 볼게요.', FU, F, after=('incomplete',), adjacent=True),
    Cushion('괜찮습니다. 이렇게 한번 여쭤볼게요.', FU, F, after=('incomplete',), adjacent=True),
    Cushion('제가 질문을 좀 어렵게 드린 것 같네요.', FU, F, after=('incomplete',), adjacent=True),
    Cushion('핵심만 다시 여쭤볼게요.', FU, F, after=('incomplete',), adjacent=True),
    Cushion('질문 취지를 다시 말씀드리면,', FU, N, after=('incomplete',), adjacent=True),
    Cushion('제가 여쭤본 부분은 조금 다른데요,', FU, N, after=('incomplete',), adjacent=True),
    Cushion('질문을 조금 바꿔 보겠습니다.', FU, N, after=('incomplete',), adjacent=True),
    Cushion('질문 요지는 조금 다릅니다.', FU, N, after=('incomplete',), adjacent=True),
    Cushion('핵심만 다시 여쭤보겠습니다.', FU, N, after=('incomplete',), adjacent=True),
    Cushion('제가 여쭤본 건 그게 아니었는데요,', FU, H, after=('incomplete',), adjacent=True),
    Cushion('질문에 대한 답이 아닌 것 같습니다.', FU, H, after=('incomplete',), adjacent=True),
    Cushion('답변이 좀 부족한 것 같습니다.', FU, H, after=('incomplete',), adjacent=True),
    Cushion('제 질문을 다시 들어 보시죠.', FU, H, after=('incomplete',), adjacent=True),
    Cushion('그건 질문하고 다른 얘기입니다.', FU, H, after=('incomplete',), adjacent=True),
    # 꼬리질문 · 바로 이어질 때 · 직전 답변 없음
    Cushion('괜찮습니다. 이렇게 여쭤보면 어떨까요.', FU, F, after=('no_answer',), adjacent=True),
    Cushion('천천히 답변하셔도 됩니다.', FU, F, after=('no_answer',), adjacent=True),
    Cushion('편하게 말씀해 주셔도 됩니다.', FU, F, after=('no_answer',), adjacent=True),
    Cushion('질문을 조금 쉽게 바꿔 볼게요.', FU, F, after=('no_answer',), adjacent=True),
    Cushion('답변이 잘 들리지 않았습니다.', FU, N, after=('no_answer',), adjacent=True),
    Cushion('답변이 없어서 이어서 여쭤보겠습니다.', FU, N, after=('no_answer',), adjacent=True),
    Cushion('질문을 바꿔서 여쭤보겠습니다.', FU, NH, after=('no_answer',), adjacent=True),
    Cushion('답변을 듣지 못했습니다.', FU, H, after=('no_answer',), adjacent=True),
    Cushion('대답을 안 하시면 곤란한데요,', FU, H, after=('no_answer',), adjacent=True),
    Cushion('답변이 없으시네요.', FU, H, after=('no_answer',), adjacent=True),
    # 꼬리질문 · 바로 이어질 때 · 목적에 맞춘 말(판정 무관)
    Cushion('앞에서 말씀하신 부분으로 돌아가 보면,', FU, FNH, types=('REVISIT',), adjacent=True),
    Cushion('다시 한번 짚어 보겠습니다.', FU, NH, types=('PRESSURE',), adjacent=True),
    Cushion('근거를 좀 더 듣고 싶은데요,', FU, FN, types=('EVIDENCE_REQUEST',), adjacent=True),
    # ---------------------------------------------------------------- 꼬리질문 · 다른 질문을 건너뛰고 돌아올 때
    # 바로 앞 질문이 아니라 그 위원이 예전에 한 질문이라는 게 드러나게 '아까 · 앞서 · 제 질문'을 넣는다
    Cushion('아까 제가 드린 질문으로 잠깐 돌아가 볼게요.', FU, F, adjacent=False),
    Cushion('앞서 여쭤본 내용과 관련해서 하나만 더 여쭤볼게요.', FU, F, adjacent=False),
    Cushion('조금 전에 여쭤본 부분이 계속 궁금했는데요,', FU, F, adjacent=False),
    Cushion('아까 이야기 나눈 부분을 조금만 더 여쭤볼게요.', FU, F, adjacent=False),
    Cushion('다시 앞의 이야기로 잠깐 돌아가 보면,', FU, F, adjacent=False),
    Cushion('아까 제 질문에 대한 답변 잘 들었는데요, 한 가지만 더 확인할게요.', FU, F, after=('hold',), adjacent=False),
    Cushion('앞서 드린 질문으로 돌아가 보겠습니다.', FU, N, adjacent=False),
    Cushion('아까 질문과 관련해서 추가로 확인하겠습니다.', FU, N, adjacent=False),
    Cushion('이전에 여쭤본 내용으로 다시 돌아가겠습니다.', FU, N, adjacent=False),
    Cushion('앞서 다룬 부분에서 하나 더 확인하겠습니다.', FU, N, adjacent=False),
    Cushion('조금 전 제 질문과 이어지는 내용인데요,', FU, N, adjacent=False),
    Cushion('앞서 여쭤본 질문과 관련해 하나 더 여쭙겠습니다.', FU, N, adjacent=False),
    Cushion('아까 제 질문에 대한 답변이 충분하지 않아서 다시 여쭤보겠습니다.', FU, N, after=('incomplete',),
            adjacent=False),
    Cushion('아까 제 질문으로 다시 돌아가 보겠습니다.', FU, H, adjacent=False),
    Cushion('앞서 여쭤본 부분은 그냥 넘어갈 수 없겠습니다.', FU, H, adjacent=False),
    Cushion('아까 그 질문 말인데요,', FU, H, adjacent=False),
    Cushion('다시 앞의 문제로 돌아가죠.', FU, H, adjacent=False),
    Cushion('아까 제가 물은 부분으로 돌아가겠습니다.', FU, H, adjacent=False),
    Cushion('앞서 질문드린 내용, 다시 짚어 보겠습니다.', FU, H, adjacent=False),
    Cushion('아까 여쭤본 부분, 아직 정리가 안 된 것 같은데요,', FU, H, after=('incomplete',), adjacent=False),
    Cushion('아까 제 질문에는 답을 제대로 못 들었습니다.', FU, H, after=('incomplete',), adjacent=False),
    Cushion('아까 제 질문에는 답을 못 들었는데요,', FU, H, after=('no_answer',), adjacent=False),
    # ---------------------------------------------------------------- 끼어들기(압박 단계별)
    Cushion('말씀 중에 죄송합니다만,', INT, F),
    Cushion('잠시만요, 하나만 여쭤볼게요.', INT, F),
    Cushion('말씀 중에 끼어들어서 죄송한데요,', INT, F),
    Cushion('잠깐만요,', INT, NH, levels=(0, 1)),
    Cushion('잠시만요,', INT, N),
    Cushion('말씀 중에 죄송한데요,', INT, N),
    Cushion('잠깐 끊겠습니다.', INT, N),
    Cushion('거기서 잠깐요.', INT, H, levels=(0, 1)),
    Cushion('잠깐, 그 부분은 그냥 넘어갈 수 없는데요,', INT, H, levels=(0, 1)),
    Cushion('잠시만요, 확인할 게 있습니다.', INT, H, levels=(0, 1)),
    Cushion('아니, 잠깐만요!', INT, H, levels=(2,)),
    Cushion('잠깐만요, 그건 좀 이상한데요,', INT, H, levels=(2,)),
    Cushion('아니, 거기서 잠깐요.', INT, H, levels=(2,)),
)


@dataclass(frozen=True)
class Situation:
    event: str
    attitude: str
    first: bool
    after: str | None
    types: frozenset[str]
    level: int
    adjacent: bool = True      # 꼬리질문: 바로 앞 턴이 같은 질문 줄기인가
    early: bool = False        # 회차 초반인가


def _has_personas(state: dict) -> bool:
    return state.get('mode') in ('custom', 'practice', 'real') and bool(state.get('persona_settings'))


def _persona_set(state: dict, judge_key: str | None) -> bool:
    settings = state.get('persona_settings') or {}
    key = judge_key or ''
    return bool(settings.get(key) or settings.get(key.split('-')[0]))


def _questions(state: dict) -> dict[str, dict]:
    return {item['id']: item for item in state.get('questions') or [] if isinstance(item, dict) and item.get('id')}


def _root(questions: dict[str, dict], question_id: str | None) -> str | None:
    question = questions.get(question_id or '')
    return (question or {}).get('parent_question_id') or question_id


def after_status(state: dict, question_id: str | None, questions: dict[str, dict] | None = None) -> str:
    """꼬리질문 직전 답변: 같은 질문 줄기에서 가장 최근에 답한 턴의 판정 → hold · incomplete · no_answer."""
    questions = questions if questions is not None else _questions(state)
    root = _root(questions, question_id)
    for turn in reversed(state.get('turns') or []):
        if turn.get('kind') == 'INTERRUPTION' or turn.get('answer') is None:
            continue
        if _root(questions, turn.get('question_id')) != root:
            continue
        if not str((turn.get('answer') or {}).get('transcript') or '').strip():
            return 'no_answer'
        judgment = turn.get('judgment') or {}
        status = str(judgment.get('update_status') or judgment.get('status') or '').lower()
        return 'incomplete' if status == 'incomplete' else 'hold'
    return 'hold'


def situation(state: dict, turn: dict, question: dict | None = None) -> Situation | None:
    """쿠션어를 고를 상황. None = 붙이지 않는다(심사위원 설정이 없는 회차의 본 질문 · 꼬리질문)."""
    event = turn.get('kind') if turn.get('kind') in EVENTS else 'QUESTION'
    judge_key = turn.get('judge_key')
    if event != 'INTERRUPTION' and not (_has_personas(state) and _persona_set(state, judge_key)):
        return None
    questions = _questions(state)
    question = question or questions.get(turn.get('question_id') or '') or {}
    attitude = attitude_of(state, judge_key)
    first = not any(t.get('judge_key') == judge_key for t in state.get('turns') or [])
    types = frozenset(str(v) for v in (question.get('question_type'), question.get('purpose_type')) if v)
    after = after_status(state, turn.get('question_id'), questions) if event == 'FOLLOWUP' else None
    turns = state.get('turns') or []
    adjacent = True
    if event == 'FOLLOWUP':
        last = turns[-1] if turns else None
        adjacent = bool(last) and _root(questions, last.get('question_id')) == _root(questions, turn.get('question_id'))
    return Situation(event=event, attitude=attitude if attitude in ATTITUDES else 'neutral', first=first,
                     after=after, types=types, level=pressure_level(state, judge_key), adjacent=adjacent,
                     early=len(turns) < EARLY_TURNS)


def strip_opener(text: str) -> str:
    """LLM 끼어들기 문장 앞의 '잠깐만요,' · '말씀 중에 죄송합니다만,' 같은 첫마디를 뗀다(본문이 남을 때만)."""
    rest = _INTERRUPT_OPENER.sub('', text, count=1).strip()
    return rest if rest else text


def fits(cushion: Cushion, body: str) -> bool:
    """이음새 규칙: 쿠션어와 질문 첫머리가 어울리는가."""
    if body.startswith(cushion.text.rstrip(',.!')):
        return False
    if cushion.connective:
        if _DISCOURSE_START.match(body):
            return False
        if _NDE.search(re.split(r'[,?.!]', body, maxsplit=1)[0][:25]):
            return False
    return True


def candidates(sit: Situation, body: str) -> list[Cushion]:
    result = []
    for cushion in CUSHIONS:
        if sit.event not in cushion.events or sit.attitude not in cushion.attitudes:
            continue
        if cushion.first is not None and (sit.event != 'QUESTION' or cushion.first != sit.first):
            continue
        if cushion.after and sit.after not in cushion.after:
            continue
        if cushion.types and not (sit.types & set(cushion.types)):
            continue
        if sit.level not in cushion.levels:
            continue
        if cushion.adjacent is not None and (sit.event != 'FOLLOWUP' or cushion.adjacent != sit.adjacent):
            continue
        if cushion.early and not sit.early:
            continue
        if fits(cushion, body):
            result.append(cushion)
    return result


def _hash(*parts: str) -> str:
    return hashlib.sha1('|'.join(parts).encode('utf-8')).hexdigest()


def choose(state: dict, turn: dict, question: dict | None = None) -> tuple[str, str]:
    """(쿠션어, 말할 질문 본문). 쿠션어를 붙이지 않으면 ('', 본문)."""
    text = str(turn.get('text') or '').strip()
    sit = situation(state, turn, question)
    if not text or sit is None:
        return '', text
    body = strip_opener(text) if sit.event == 'INTERRUPTION' else text
    seed = f"{state.get('round_id') or ''}:{turn.get('question_id') or ''}:{sit.event}"
    skippable = sit.event == 'QUESTION' or (sit.event == 'FOLLOWUP' and sit.adjacent)
    if skippable and int(_hash(seed, 'skip')[:4], 16) % 100 < SKIP_PERCENT[sit.attitude]:
        return '', text
    pool = candidates(sit, body)
    if not pool:
        return '', text
    history = [(t.get('judge_key'), t['lead_in']) for t in state.get('turns') or [] if t.get('lead_in')]
    used = Counter(lead for _, lead in history)
    last = history[-1][1] if history else None
    recent = set([lead for judge, lead in history if judge == turn.get('judge_key')][-2:]) | ({last} if last else set())
    fresh = ([c for c in pool if c.text not in recent] or [c for c in pool if c.text != last] or pool)
    best = min(fresh, key=lambda c: (used[c.text], _hash(seed, c.text)))
    return best.text, body


def join(lead: str, body: str) -> str:
    return f'{lead} {body}' if lead else body


def decorate(state: dict, turn: dict, question: dict | None = None) -> None:
    """새 턴(아직 state['turns']에 넣기 전)에 쿠션어를 정해 lead_in · spoken_text 로 남긴다. text 는 그대로."""
    lead, body = choose(state, turn, question)
    turn['lead_in'] = lead
    spoken = join(lead, body)
    if spoken != turn.get('text'):
        turn['spoken_text'] = spoken
    else:
        turn.pop('spoken_text', None)


def preview(state: dict | None, questions: list[dict]) -> list[str]:
    """대기열 질문들을 차례로 물었을 때 말할 문장(TTS 미리 합성용). 실제 턴과 같은 규칙 · 같은 시드라서
    그 사이에 이력이 바뀌지 않으면 decorate 결과와 같다."""
    if not state:
        return [str(q.get('question_text') or '') for q in questions]
    sim = {**state, 'turns': list(state.get('turns') or [])}
    result = []
    for question in questions:
        root = question.get('parent_question_id')
        followup = bool(root) and any(t.get('kind') == 'QUESTION' and t.get('question_id') == root for t in sim['turns'])
        turn = {'kind': 'FOLLOWUP' if followup else 'QUESTION', 'question_id': question.get('id'),
                'judge_key': question.get('asker'), 'text': question.get('question_text') or '',
                'answer': None, 'judgment': None}
        decorate(sim, turn, question)
        sim['turns'].append(turn)
        result.append(turn.get('spoken_text') or turn['text'])
    return result
