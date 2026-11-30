"""연습 모드: 부문별 개념 타이핑 퀴즈 (+ 부문 목록, 모드 옵션 API).

Quiz items are generated once per (proposal, section, analysis run) from the evidence paragraphs the analysis
already stored (evaluation-item refs, the section's question refs, RFP-alignment refs) and cached in SQLite, so
reopening a section is instant. Every item cites one source paragraph. Generation uses the app's configured LLM
gateway (PTSSAM_AI_PROVIDER); if it is unavailable or returns too few grounded items, number-cloze items are built
from the same paragraphs without a model call.

Grading is tolerant: NFKC/case/space/punctuation normalization, Korean number parsing (3억 5천만, 1,200, 3.5억)
with unit comparison, near-miss acceptance by Hangul jamo edit distance, and an optional LLM judge for free-text
(requirement → our answer) items with a keyword-overlap fallback.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import threading
import unicodedata
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import lab_store, modes
from .lab_auth import current_user

logger = logging.getLogger('ptssam.practice_quiz')
router = APIRouter()

QUIZ_SIZE = 8
MIN_GROUNDED_ITEMS = 4
MAX_SOURCES = 14
MAX_QUOTE_CHARS = 900
TYPE_LABELS = {'TERM': '핵심 용어', 'NUMBER': '숫자·수치', 'REQUIREMENT': '요구사항 → 우리 답'}
TIME_LIMITS = {'TERM': 25, 'NUMBER': 25, 'REQUIREMENT': 60}
SOURCE_PRIORITY = {'PROPOSAL': 0, 'EXPECTED_QA': 1, 'RFP': 2, 'PRESENTATION': 3}
NOT_FOUND = '제안서를 찾을 수 없습니다.'

# ---------------------------------------------------------------- normalization & numbers

_PUNCT = re.compile(r'[\s\W_]+', re.UNICODE)


def normalize(text: Any) -> str:
    """NFKC, lower case, no spaces or punctuation (keeps letters, digits, Hangul, '.' in numbers and '%')."""
    value = unicodedata.normalize('NFKC', str(text or '')).lower()
    value = value.replace('%', '퍼센트')
    value = re.sub(r'(?<=\d),(?=\d{3})', '', value)
    value = re.sub(r'(?<=\d)\.(?=\d)', '점', value)
    return _PUNCT.sub('', value)


_BIG = {'조': 1e12, '억': 1e8, '만': 1e4}
_SMALL = {'천': 1e3, '백': 1e2, '십': 10.0}
UNITS = ('퍼센트', '%', '밀리초', 'ms', '개월', '편성', '페이지', '시간', '달러', '량', '년', '월', '일', '분', '초',
         'km', 'kg', 'mm', 'm', '원', '명', '개', '건', '회', '대', '주', '톤', '배', '쪽', '곳', '종', '점', '조', 'kw', 'mw')
UNIT_SYNONYMS = {'퍼센트': '%', '밀리초': 'ms', '페이지': '쪽'}
_NUM_SPAN = re.compile(r'\d[\d,]*(?:\.\d+)?(?:\s*(?:조|억|만|천|백|십|\d[\d,]*(?:\.\d+)?))*')
_TOKEN = re.compile(r'(\d[\d,]*(?:\.\d+)?)|(조|억|만|천|백|십)')


def parse_korean_number(text: str) -> float | None:
    """'3억 5천만' → 350000000, '1,200' → 1200, '3.5억' → 350000000. None when no digits."""
    compact = re.sub(r'\s+', '', str(text or ''))
    tokens = _TOKEN.findall(compact)
    if not any(num for num, _ in tokens):
        return None
    total, section, current = 0.0, 0.0, None
    for num, unit in tokens:
        if num:
            if current is not None:   # two bare numbers in a row: keep the first quantity only
                break
            current = float(num.replace(',', ''))
        elif unit in _SMALL:
            section += (current if current is not None else 1.0) * _SMALL[unit]
            current = None
        elif unit in _BIG:
            section += current if current is not None else 0.0
            total += (section or 1.0) * _BIG[unit]
            section, current = 0.0, None
    return total + section + (current or 0.0)


def _unit_raw(tail: str) -> tuple[int, str]:
    """Length of the unit text at the start of `tail` (leading spaces included) and the normalized unit."""
    stripped = tail.lstrip()
    lead = len(tail) - len(stripped)
    lowered = unicodedata.normalize('NFKC', stripped).lower()
    for unit in sorted(UNITS, key=len, reverse=True):
        if lowered.startswith(unit):
            return lead + len(unit), UNIT_SYNONYMS.get(unit, unit)
    return 0, ''


def _unit_after(text: str) -> str:
    return _unit_raw(text)[1]


def quantities(text: Any) -> list[tuple[float, str]]:
    """(value, unit) pairs found in free text. Units are normalized ('퍼센트' → '%')."""
    value = unicodedata.normalize('NFKC', str(text or ''))
    result = []
    for match in _NUM_SPAN.finditer(value):
        number = parse_korean_number(match.group(0))
        if number is None:
            continue
        result.append((number, _unit_after(value[match.end():match.end() + 6])))
    return result


def _same_number(a: float, b: float) -> bool:
    return abs(a - b) <= max(1e-9, 1e-6 * max(abs(a), abs(b)))


# ---------------------------------------------------------------- jamo edit distance

_CHO = 'ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ'
_JUNG = 'ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ'
_JONG = ' ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ'


def jamo(text: str) -> str:
    out = []
    for ch in text:
        code = ord(ch) - 0xAC00
        if 0 <= code < 11172:
            out.append(_CHO[code // 588])
            out.append(_JUNG[(code % 588) // 28])
            if code % 28:
                out.append(_JONG[code % 28])
        else:
            out.append(ch)
    return ''.join(out)


def edit_distance(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a or not b:
        return max(len(a), len(b))
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb)))
        previous = current
    return previous[-1]


def jamo_similarity(a: str, b: str) -> float:
    ja, jb = jamo(normalize(a)), jamo(normalize(b))
    if not ja and not jb:
        return 1.0
    return 1.0 - edit_distance(ja, jb) / max(len(ja), len(jb))


# ---------------------------------------------------------------- grading

NEAR_MISS_SIMILARITY = 0.8


def _keywords(text: str) -> list[str]:
    words = re.findall(r'[0-9A-Za-z가-힣]{2,}', unicodedata.normalize('NFKC', text or ''))
    stop = {'있습니다', '합니다', '입니다', '그리고', '또는', '대한', '위한', '통해', '으로', '에서', '하는', '하여', '있는',
            '제안서', '우리는', '당사는', '제안사'}
    seen, result = set(), []
    for word in words:
        key = normalize(re.sub(r'(은|는|이|가|을|를|의|에|과|와|로|으로|도|만)$', '', word))
        if len(key) >= 2 and key not in stop and key not in seen:
            seen.add(key)
            result.append(key)
    return result


def grade_text(expected: str, accepted: list[str], answer: str) -> dict:
    user = normalize(answer)
    if not user:
        return {'correct': False, 'verdict': 'empty'}
    targets = [normalize(item) for item in [expected, *accepted] if normalize(item)]
    if user in targets:
        return {'correct': True, 'verdict': 'exact'}
    for target in targets:   # answer with a trailing particle/copula ("152량입니다", "RCM이요")
        if target in user and len(user) - len(target) <= 6:
            return {'correct': True, 'verdict': 'exact'}
    given_numbers = sorted(v for v, _ in quantities(answer))
    # near-miss forgives typos, never a different number ("150량" for "152량")
    best = max((jamo_similarity(answer, item) for item in [expected, *accepted]
                if normalize(item) and sorted(v for v, _ in quantities(item)) == given_numbers), default=0.0)
    longest = max((len(jamo(t)) for t in targets), default=0)
    if longest >= 4 and best >= NEAR_MISS_SIMILARITY:
        return {'correct': True, 'verdict': 'near', 'similarity': round(best, 2)}
    return {'correct': False, 'verdict': 'wrong', 'similarity': round(best, 2)}


def grade_number(expected: str, accepted: list[str], answer: str) -> dict:
    wanted = [q for item in [expected, *accepted] for q in quantities(item)]
    given = quantities(answer)
    if not given:
        result = grade_text(expected, accepted, answer)   # e.g. a spelled-out answer that matches literally
        return result if result['correct'] else {'correct': False, 'verdict': 'no_number'}
    for value, unit in given:
        for target_value, target_unit in wanted:
            if not _same_number(value, target_value):
                continue
            if unit and target_unit and unit != target_unit:
                return {'correct': False, 'verdict': 'unit_mismatch'}
            if target_unit and not unit:
                return {'correct': True, 'verdict': 'unit_missing'}
            return {'correct': True, 'verdict': 'exact'}
    return {'correct': False, 'verdict': 'wrong'}


def grade_free_keywords(expected: str, accepted: list[str], answer: str) -> dict:
    exact = grade_text(expected, accepted, answer)
    if exact['correct']:
        return exact
    user = normalize(answer)
    keys = _keywords(expected)
    if not keys or not user:
        return {'correct': False, 'verdict': 'wrong'}
    hit = sum(1 for key in keys if key in user or any(jamo_similarity(key, w) >= 0.85 for w in _keywords(answer)))
    numbers_ok = all(any(_same_number(v, u) for u, _ in quantities(answer)) for v, _ in quantities(expected))
    ratio = hit / len(keys)
    correct = ratio >= 0.5 and numbers_ok
    return {'correct': correct, 'verdict': 'keywords' if correct else 'wrong', 'coverage': round(ratio, 2)}


FREE_JUDGE_PROMPT = (
    '너는 제안 발표 연습 퀴즈의 채점자다. question은 RFP 요구사항이나 제안 내용에 대한 질문, expected는 제안서 근거로 만든 '
    '모범 답, answer는 사용자가 타이핑한 답이다. 사용자의 답이 모범 답의 핵심 내용(핵심 수단·수치·대상)을 의미상 담고 있으면 '
    'correct=true다. 표현·어순·띄어쓰기·맞춤법 차이와 생략된 부연 설명은 감점하지 않는다. 모범 답과 다른 수치나 사실을 말하거나, '
    '질문과 무관하거나, 너무 막연하면 false다. feedback은 한국어 한 문장으로 무엇이 맞고 빠졌는지 말한다. 근거에 없는 사실을 '
    '덧붙이지 않는다.')
FREE_JUDGE_SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['correct', 'feedback'],
                     'properties': {'correct': {'type': 'boolean'}, 'feedback': {'type': 'string'}}}


def grade(item: dict, answer: str, *, gateway=None) -> dict:
    """Grade one typed answer. `gateway` (optional) enables the LLM judge for REQUIREMENT items."""
    expected = str(item.get('answer') or '')
    accepted = [str(a) for a in item.get('accepted_answers') or [] if str(a).strip()]
    if not normalize(answer):
        return {'correct': False, 'verdict': 'empty'}
    kind = item.get('answer_format') or ('NUMBER' if item.get('type') == 'NUMBER' else
                                         'FREE' if item.get('type') == 'REQUIREMENT' else 'SHORT')
    if kind == 'NUMBER':
        return grade_number(expected, accepted, answer)
    if kind == 'FREE':
        quick = grade_text(expected, accepted, answer)
        if quick['correct']:
            return quick
        if gateway is not None:
            try:
                result = gateway.generate_json(
                    task='session_updates', schema_name='ptssam_practice_quiz_grade', schema=FREE_JUDGE_SCHEMA,
                    system_prompt=FREE_JUDGE_PROMPT,
                    payload={'question': item.get('question'), 'expected': expected, 'answer': answer[:600]})
                return {'correct': bool(result.data.get('correct')), 'verdict': 'llm',
                        'feedback': str(result.data.get('feedback') or '')[:240]}
            except Exception:
                logger.warning('LLM quiz grading failed; using keyword overlap', exc_info=True)
        return grade_free_keywords(expected, accepted, answer)
    return grade_text(expected, accepted, answer)


VERDICT_TEXT = {'exact': '정답', 'near': '정답(오타 허용)', 'unit_missing': '정답(단위는 함께 말해 주세요)',
                'keywords': '정답(핵심어 일치)', 'llm': '', 'wrong': '오답', 'empty': '답을 입력하지 않았습니다',
                'no_number': '숫자로 답해 주세요', 'unit_mismatch': '단위가 다릅니다', 'timeout': '시간 초과'}


# ---------------------------------------------------------------- sources for a section

def _ref_key(ref: dict) -> tuple:
    return (ref.get('file_id'), ref.get('locator'), str(ref.get('quote') or '')[:80])


def section_sources(analysis: dict, section_key: str, limit: int = MAX_SOURCES) -> tuple[list[dict], list[dict]]:
    """Numbered evidence paragraphs (S1..) for one section, proposal first, plus requirement→proposal pairs."""
    refs: list[dict] = []
    seen: set = set()

    def add(ref):
        if not isinstance(ref, dict) or not str(ref.get('quote') or '').strip():
            return None
        key = _ref_key(ref)
        if key not in seen:
            seen.add(key)
            refs.append(ref)
        return key

    item = next((i for i in analysis.get('evaluation_items') or [] if isinstance(i, dict) and i.get('key') == section_key), None)
    for ref in (item or {}).get('evidence_refs') or []:
        add(ref)
    pairs_raw = []
    for finding in analysis.get('alignment') or []:
        if isinstance(finding, dict) and finding.get('item_key') == section_key:
            add(finding.get('rfp_ref'))
            keys = [add(ref) for ref in finding.get('proposal_refs') or []]
            pairs_raw.append((finding.get('requirement'), [k for k in keys if k]))
    for question in analysis.get('questions') or []:
        if isinstance(question, dict) and question.get('item_key') == section_key:
            for ref in question.get('evidence_refs') or []:
                add(ref)
    ordered = sorted(enumerate(refs), key=lambda pair: (SOURCE_PRIORITY.get(pair[1].get('source_type'), 9), pair[0]))
    # keep a mix: never drop every RFP paragraph in favour of proposal ones
    chosen = [ref for _, ref in ordered][:limit]
    rfp_left = [ref for _, ref in ordered if ref.get('source_type') == 'RFP' and ref not in chosen]
    if rfp_left and not any(ref.get('source_type') == 'RFP' for ref in chosen) and chosen:
        chosen[-1] = rfp_left[0]
    sources = [{'id': f'S{index}', 'file_id': ref.get('file_id') or '', 'source_type': ref.get('source_type') or '',
                'locator': ref.get('locator') or '', 'section': ref.get('section') or '',
                'quote': str(ref.get('quote') or '').strip()[:MAX_QUOTE_CHARS]}
               for index, ref in enumerate(chosen, 1)]
    by_key = {(s['file_id'], s['locator'], s['quote'][:80]): s['id'] for s in sources}
    pairs = []
    for requirement, keys in pairs_raw:
        ids = [by_key[k] for k in keys if k in by_key]
        if requirement and ids:
            pairs.append({'requirement': str(requirement), 'proposal_source_ids': ids})
    return sources, pairs[:6]


# ---------------------------------------------------------------- generation

QUIZ_PROMPT = (
    '너는 제안 발표 직전의 발표자를 위한 개념 확인 퀴즈 출제자다. sources는 사용자의 RFP·제안서·예상 Q&A에서 뽑은 근거 문단이고, '
    'section은 RFP 평가 항목이다. 이 평가 항목에 대해 발표자가 외워 두어야 할 핵심 개념과 사실을 묻는 타이핑 퀴즈를 만든다.\n'
    '규칙:\n'
    '1. 모든 문항은 sources의 한 문단(source_id)에만 근거한다. 문단에 없는 사실·수치는 절대 만들지 않는다.\n'
    '2. type: TERM(핵심 용어·이름·방식), NUMBER(수량·기간·비율·금액 등 숫자, 답에 단위 포함), REQUIREMENT(RFP 요구사항에 대해 '
    '우리 제안서가 내놓은 대응을 한두 문장으로). 가능하면 세 유형을 고르게 섞는다. requirements가 주어지면 REQUIREMENT 문항에 우선 쓴다.\n'
    '3. TERM·NUMBER의 answer는 짧게(한 단어~한 구절) 쓰고, 근거 문단에 그대로 나오는 표현을 쓴다. accepted_answers에는 같은 뜻의 '
    '다른 표기(약어, 영문, 띄어쓰기 변형)를 넣는다. answer_format은 TERM=SHORT, NUMBER=NUMBER, REQUIREMENT=FREE.\n'
    '4. question에는 정답을 쓰지 않는다. "제안서에서 ~은/는?"처럼 무엇을 답해야 하는지 분명히 묻는다(예: "제안서의 목표 응답 지연은?").\n'
    '5. explanation은 정답의 근거를 한 문장으로 요약한다. 문항끼리 겹치지 않게 한다. 한국어로 쓴다.')


def _schema(source_ids: list[str]) -> dict:
    item = {'type': 'object', 'additionalProperties': False,
            'required': ['type', 'question', 'answer', 'accepted_answers', 'answer_format', 'source_id', 'explanation'],
            'properties': {'type': {'type': 'string', 'enum': list(TYPE_LABELS)},
                           'question': {'type': 'string'}, 'answer': {'type': 'string'},
                           'accepted_answers': {'type': 'array', 'items': {'type': 'string'}},
                           'answer_format': {'type': 'string', 'enum': ['SHORT', 'NUMBER', 'FREE']},
                           'source_id': {'type': 'string', 'enum': source_ids},
                           'explanation': {'type': 'string'}}}
    return {'type': 'object', 'additionalProperties': False, 'required': ['items'],
            'properties': {'items': {'type': 'array', 'items': item}}}


def validate_items(raw_items: list[dict], sources: list[dict]) -> list[dict]:
    """Keep only grounded, non-leaking, distinct items; give each an id."""
    by_id = {s['id']: s for s in sources}
    result, seen = [], set()
    for raw in raw_items or []:
        if not isinstance(raw, dict):
            continue
        kind = raw.get('type')
        question, answer = str(raw.get('question') or '').strip(), str(raw.get('answer') or '').strip()
        source = by_id.get(raw.get('source_id'))
        if kind not in TYPE_LABELS or not question or not answer or source is None:
            continue
        quote = source['quote']
        accepted = [str(a).strip() for a in raw.get('accepted_answers') or [] if str(a).strip()][:6]
        if kind == 'NUMBER':
            wanted = quantities(answer)
            if not wanted or not any(_same_number(v, q) for v, _ in wanted for q, _ in quantities(quote)):
                continue
            if any(_same_number(v, q) for v, _ in wanted for q, _ in quantities(question)):
                continue   # the question gives the number away
        elif kind == 'TERM':
            if not any(normalize(a) and normalize(a) in normalize(quote) for a in [answer, *accepted]):
                continue
            if len(normalize(answer)) >= 2 and normalize(answer) in normalize(question):
                continue
        key = normalize(question)
        if key in seen:
            continue
        seen.add(key)
        fmt = {'TERM': 'SHORT', 'NUMBER': 'NUMBER', 'REQUIREMENT': 'FREE'}[kind]
        result.append({'id': hashlib.sha1(f"{source['id']}:{question}".encode()).hexdigest()[:12], 'type': kind,
                       'question': question[:300], 'answer': answer[:400], 'accepted_answers': accepted,
                       'answer_format': fmt, 'source_id': source['id'],
                       'explanation': str(raw.get('explanation') or '').strip()[:300]})
    return result


_SENTENCE = re.compile(r'[^.!?\n。]+[.!?。]?')


def cloze_items(sources: list[dict], limit: int = QUIZ_SIZE, exclude: set[str] | None = None) -> list[dict]:
    """No-model fallback: blank out a number(+unit) in a source sentence ("빈칸에 들어갈 값은?")."""
    items, seen = [], set(exclude or ())
    for source in sources:
        for sentence in _SENTENCE.findall(source['quote']):
            sentence = sentence.strip()
            if len(sentence) < 12:
                continue
            match = next((m for m in _NUM_SPAN.finditer(sentence)
                          if _unit_after(sentence[m.end():m.end() + 6]) and parse_korean_number(m.group(0))), None)
            if match is None:
                continue
            cut, _unit = _unit_raw(sentence[match.end():])
            answer = (match.group(0) + sentence[match.end():match.end() + cut]).strip()
            blanked = f"{sentence[:match.start()]}____{sentence[match.end() + cut:]}".strip()
            question = f'빈칸에 들어갈 값은? “{blanked[:220]}”'
            key = normalize(question)
            if key in seen:
                continue
            seen.add(key)
            items.append({'id': hashlib.sha1(f"{source['id']}:{question}".encode()).hexdigest()[:12], 'type': 'NUMBER',
                          'question': question, 'answer': answer, 'accepted_answers': [], 'answer_format': 'NUMBER',
                          'source_id': source['id'], 'explanation': '근거 문단의 수치입니다.'})
            break
        if len(items) >= limit:
            break
    return items


def generate_items(analysis: dict, section: dict, sources: list[dict], pairs: list[dict], *, gateway=None,
                   size: int = QUIZ_SIZE) -> tuple[list[dict], str]:
    items: list[dict] = []
    generator = 'cloze'
    if gateway is not None and sources:
        try:
            result = gateway.generate_json(
                task='session_updates', schema_name='ptssam_practice_quiz', schema=_schema([s['id'] for s in sources]),
                system_prompt=QUIZ_PROMPT,
                payload={'section': {'key': section['key'], 'name': section['name']}, 'count': size,
                         'sources': [{k: s[k] for k in ('id', 'source_type', 'section', 'quote')} for s in sources],
                         'requirements': pairs})
            items = validate_items(result.data.get('items') or [], sources)[:size]
            generator = 'llm'
        except Exception:
            logger.warning('quiz generation failed for section %s; using cloze items', section.get('key'), exc_info=True)
    if len(items) < MIN_GROUNDED_ITEMS:
        extra = cloze_items(sources, size - len(items), exclude={normalize(i['question']) for i in items})
        items = items + extra
        generator = 'llm+cloze' if generator == 'llm' and extra else generator
    return items[:size], generator


# ---------------------------------------------------------------- storage

def _db():
    db = lab_store._connect()
    db.executescript('''
        CREATE TABLE IF NOT EXISTS lab_practice_quiz (
            project_id TEXT NOT NULL, section_key TEXT NOT NULL, analyzed_at TEXT, generator TEXT,
            items_json TEXT NOT NULL, sources_json TEXT NOT NULL, created_at TEXT NOT NULL,
            PRIMARY KEY(project_id, section_key)
        );
        CREATE TABLE IF NOT EXISTS lab_practice_scores (
            owner_id TEXT NOT NULL, project_id TEXT NOT NULL, section_key TEXT NOT NULL,
            best_score INTEGER NOT NULL DEFAULT 0, best_correct INTEGER NOT NULL DEFAULT 0,
            best_total INTEGER NOT NULL DEFAULT 0, best_combo INTEGER NOT NULL DEFAULT 0,
            plays INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL,
            PRIMARY KEY(owner_id, project_id, section_key)
        );''')
    return db


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def cached_quiz(project_id: str, section_key: str, analyzed_at: str | None) -> dict | None:
    with _db() as db:
        row = db.execute('SELECT * FROM lab_practice_quiz WHERE project_id=? AND section_key=?',
                         (project_id, section_key)).fetchone()
    if row is None or (row['analyzed_at'] or '') != (analyzed_at or ''):
        return None
    return {'items': json.loads(row['items_json']), 'sources': json.loads(row['sources_json']),
            'generator': row['generator'], 'created_at': row['created_at']}


def save_quiz(project_id: str, section_key: str, analyzed_at: str | None, quiz: dict) -> None:
    with _db() as db:
        db.execute('INSERT OR REPLACE INTO lab_practice_quiz(project_id,section_key,analyzed_at,generator,items_json,'
                   'sources_json,created_at) VALUES(?,?,?,?,?,?,?)',
                   (project_id, section_key, analyzed_at or '', quiz['generator'],
                    json.dumps(quiz['items'], ensure_ascii=False), json.dumps(quiz['sources'], ensure_ascii=False),
                    quiz['created_at']))


def best_scores(owner: str | None, project_id: str) -> dict[str, dict]:
    with _db() as db:
        rows = db.execute('SELECT * FROM lab_practice_scores WHERE owner_id IS ? AND project_id=?',
                          (owner, project_id)).fetchall()
    return {row['section_key']: {'best_score': row['best_score'], 'best_correct': row['best_correct'],
                                 'best_total': row['best_total'], 'best_combo': row['best_combo'], 'plays': row['plays'],
                                 'updated_at': row['updated_at']} for row in rows}


def record_result(owner: str | None, project_id: str, section_key: str, *, score: int, correct: int, total: int,
                  max_combo: int) -> dict:
    with _db() as db:
        row = db.execute('SELECT * FROM lab_practice_scores WHERE owner_id IS ? AND project_id=? AND section_key=?',
                         (owner, project_id, section_key)).fetchone()
        previous = row['best_score'] if row else None
        new_best = previous is None or score > previous
        if row is None:
            db.execute('INSERT INTO lab_practice_scores(owner_id,project_id,section_key,best_score,best_correct,best_total,'
                       'best_combo,plays,updated_at) VALUES(?,?,?,?,?,?,?,1,?)',
                       (owner, project_id, section_key, score, correct, total, max_combo, _now()))
        elif new_best:
            db.execute('UPDATE lab_practice_scores SET best_score=?, best_correct=?, best_total=?, best_combo=?, '
                       'plays=plays+1, updated_at=? WHERE owner_id IS ? AND project_id=? AND section_key=?',
                       (score, correct, total, max(max_combo, row['best_combo']), _now(), owner, project_id, section_key))
        else:
            db.execute('UPDATE lab_practice_scores SET plays=plays+1, best_combo=MAX(best_combo, ?), updated_at=? '
                       'WHERE owner_id IS ? AND project_id=? AND section_key=?',
                       (max_combo, _now(), owner, project_id, section_key))
    return {'best_score': max(score, previous or 0), 'previous_best': previous, 'new_best': new_best}


# ---------------------------------------------------------------- service

_gen_locks: dict[tuple[str, str], threading.Lock] = {}
_gen_guard = threading.Lock()


def _gateway():
    try:
        from .bedrock_gateway import configured_gateway
        return configured_gateway()
    except Exception:
        logger.warning('LLM gateway not configured; quiz uses cloze items and keyword grading', exc_info=True)
        return None


def _project(project_id: str, owner: str | None) -> tuple[dict, dict]:
    from .rounds import get_project, project_analysis  # lazy: rounds imports modes
    project = get_project(project_id, owner)
    if project is None:
        raise KeyError(NOT_FOUND)
    analysis = project_analysis(project)
    if (project.get('status') or 'READY') != 'READY' or not analysis:
        raise ValueError('제안서 분석이 끝난 뒤에 연습할 수 있습니다.')
    return project, analysis


def list_sections(project_id: str, owner: str | None) -> dict:
    project, analysis = _project(project_id, owner)
    best = best_scores(owner, project_id)
    result = []
    for section in modes.sections(analysis):
        cached = cached_quiz(project_id, section['key'], analysis.get('analyzed_at'))
        result.append({**section, 'best': best.get(section['key']), 'quiz_ready': cached is not None,
                       'quiz_count': len(cached['items']) if cached else None})
    return {'proposal_id': project_id, 'title': project.get('title'), 'sections': result}


def get_quiz(project_id: str, owner: str | None, section_key: str, *, refresh: bool = False) -> dict:
    project, analysis = _project(project_id, owner)
    section = next((s for s in modes.sections(analysis) if s['key'] == section_key), None)
    if section is None:
        raise KeyError('부문을 찾을 수 없습니다.')
    analyzed_at = analysis.get('analyzed_at')
    quiz = None if refresh else cached_quiz(project_id, section_key, analyzed_at)
    cached = quiz is not None
    if quiz is None:
        with _gen_guard:
            lock = _gen_locks.setdefault((project_id, section_key), threading.Lock())
        with lock:
            quiz = None if refresh else cached_quiz(project_id, section_key, analyzed_at)
            if quiz is None:
                sources, pairs = section_sources(analysis, section_key)
                items, generator = generate_items(analysis, section, sources, pairs, gateway=_gateway())
                quiz = {'items': items, 'sources': sources, 'generator': generator, 'created_at': _now()}
                if items:
                    save_quiz(project_id, section_key, analyzed_at, quiz)
    if not quiz['items']:
        raise ValueError('이 부문의 근거 문단에서 퀴즈를 만들지 못했습니다.')
    return {'proposal_id': project_id, 'title': project.get('title'), 'section': section, 'cached': cached,
            'generator': quiz['generator'], 'best': best_scores(owner, project_id).get(section_key),
            'items': [public_item(item) for item in quiz['items']]}


def public_item(item: dict) -> dict:
    hint = {'NUMBER': '숫자와 단위로 답하세요', 'SHORT': '한 단어~한 구절로 답하세요',
            'FREE': '한두 문장으로 핵심만 답하세요'}[item['answer_format']]
    return {'id': item['id'], 'type': item['type'], 'type_label': TYPE_LABELS[item['type']], 'question': item['question'],
            'answer_format': item['answer_format'], 'hint': hint, 'time_limit_sec': TIME_LIMITS[item['type']]}


def _source_out(project_id: str, source: dict | None) -> dict | None:
    if not source:
        return None
    from .rounds import file_names
    return {**{k: source.get(k) for k in ('file_id', 'source_type', 'locator', 'section', 'quote')},
            'file_name': file_names(project_id).get(source.get('file_id') or '', '')}


def grade_answer(project_id: str, owner: str | None, section_key: str, item_id: str, answer: str,
                 timed_out: bool = False) -> dict:
    project, analysis = _project(project_id, owner)
    quiz = cached_quiz(project_id, section_key, analysis.get('analyzed_at'))
    if quiz is None:
        raise KeyError('퀴즈를 다시 열어 주세요.')
    item = next((i for i in quiz['items'] if i['id'] == item_id), None)
    if item is None:
        raise KeyError('문항을 찾을 수 없습니다.')
    if timed_out:
        result = {'correct': False, 'verdict': 'timeout'}
    else:
        gateway = _gateway() if item['answer_format'] == 'FREE' else None
        result = grade(item, answer, gateway=gateway)
    source = next((s for s in quiz['sources'] if s['id'] == item['source_id']), None)
    return {**result, 'verdict_text': result.get('feedback') or VERDICT_TEXT.get(result['verdict'], ''),
            'expected': item['answer'], 'accepted_answers': item.get('accepted_answers') or [],
            'explanation': item.get('explanation') or '', 'source': _source_out(project_id, source)}


# ---------------------------------------------------------------- API

class GradeBody(BaseModel):
    item_id: str = Field(..., min_length=1, max_length=40)
    answer: str = Field('', max_length=2000)
    timed_out: bool = False


class ResultBody(BaseModel):
    score: int = Field(..., ge=0, le=100000)
    correct: int = Field(0, ge=0, le=100)
    total: int = Field(0, ge=0, le=100)
    max_combo: int = Field(0, ge=0, le=100)


async def _call(fn, *args, **kwargs):
    try:
        return await asyncio.to_thread(fn, *args, **kwargs)
    except KeyError as exc:
        message = exc.args[0] if exc.args and isinstance(exc.args[0], str) else NOT_FOUND
        return JSONResponse({'error': message}, status_code=404)
    except ValueError as exc:
        return JSONResponse({'error': str(exc)}, status_code=409)
    except Exception as exc:
        logger.exception('practice request failed')
        return JSONResponse({'error': f'처리하지 못했습니다. 잠시 후 다시 시도해 주세요. ({type(exc).__name__})'},
                            status_code=502)


@router.get('/api/modes/options')
async def mode_options():
    return modes.options_catalog()


@router.get('/api/proposals/{project_id}/practice/sections')
async def practice_sections(project_id: str):
    return await _call(list_sections, project_id, current_user.get())


@router.get('/api/proposals/{project_id}/practice/quiz/{section_key}')
async def practice_quiz(project_id: str, section_key: str, refresh: bool = False):
    return await _call(get_quiz, project_id, current_user.get(), section_key, refresh=refresh)


@router.post('/api/proposals/{project_id}/practice/quiz/{section_key}/grade')
async def practice_grade(project_id: str, section_key: str, body: GradeBody):
    return await _call(grade_answer, project_id, current_user.get(), section_key, body.item_id, body.answer,
                       body.timed_out)


@router.post('/api/proposals/{project_id}/practice/quiz/{section_key}/result')
async def practice_result(project_id: str, section_key: str, body: ResultBody):
    owner = current_user.get()

    def run():
        _project(project_id, owner)
        return record_result(owner, project_id, section_key, score=body.score, correct=body.correct,
                             total=body.total, max_combo=body.max_combo)
    return await _call(run)

