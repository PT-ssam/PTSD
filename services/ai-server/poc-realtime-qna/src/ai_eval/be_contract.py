"""BE↔AI 계약 v1.1 (계약 추가분 동결본) — PoC 내부 형식 ↔ 경계 형식 변환과 검증.

정본 스키마: contracts/be_ai_v1_1.json. 설명: docs/sprint-1123/13-contract-v1.1-freeze.md.

계약 추가분:
  ① 페르소나 콜백 questions[].meta    — 질문 세트의 정적 컬럼(생성 시 1회). 변하는 값은 AI ai.question_stats가 정본.
  ② WS judgment.update                 — updateStatus(complete|hold|incomplete) + feedback{summary, numericIssues,
                                          weakLogic, suggestions}
  ③ judgment.update.resolution         — RESOLVED|UNVERIFIABLE|UNRESOLVED 3값(PARTIAL 폐기, D34)
  ④ WS followup.added.purposeType      — EVIDENCE_REQUEST|FACT_CHECK|REVISIT|PRESSURE (D18·D21)

AI 내부 키(J1~J5, BIZ…, PRESENTATION, locator 문자열)는 여기서만 경계 형식으로 바뀐다(02 3.3·8.2·8.6).
"""
from __future__ import annotations

import json
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

CONTRACT_PATH = Path(__file__).resolve().parents[2] / 'contracts' / 'be_ai_v1_1.json'
CONTRACT_VERSION = '1.2.1'
BASE_PROMPT_VERSION = 'persona-prompt/v1+judge-agents-v1.1'

# 02 8.2: PoC base_role / judge key → BE field code (신규 5대분야 + 구 보안/도메인 호환)
ROLE_FIELD = {'BIZ': 'FINANCE', 'TEC': 'TECHNOLOGY', 'OPS': 'OPERATIONS', 'QSS': 'DELIVERY', 'PRF': 'BUSINESS'}
FIELD_ROLE = {
    'BUSINESS': 'PRF', 'TECHNOLOGY': 'TEC', 'DELIVERY': 'QSS', 'FINANCE': 'BIZ', 'OPERATIONS': 'OPS',
    'SECURITY': 'QSS', 'DOMAIN': 'PRF',
}
# PoC 위원 키 순서 = agent_prompts.JUDGE_KEYS × BASE_ROLES (09 문서의 J번호와 다르다 — 분야는 base_role로 찾는 게 정답)
JUDGE_ROLE = {'J1': 'BIZ', 'J2': 'TEC', 'J3': 'OPS', 'J4': 'QSS', 'J5': 'PRF'}
# 02 8.6: PoC source_type → BE project_file_type
FILE_TYPE = {'RFP': 'RFP', 'PROPOSAL': 'PROPOSAL', 'EXPECTED_QA': 'EXPECTED_QA', 'PRESENTATION': 'ADDITIONAL',
             'ADDITIONAL': 'ADDITIONAL'}
# D34: 질문 업데이트 status → (grade, resolution); hold is stored internally as 'unclassified'
STATUS_GRADE = {'complete': ('BLUE', 'RESOLVED'), 'hold': ('YELLOW', 'UNVERIFIABLE'),
                'incomplete': ('RED', 'UNRESOLVED')}
INTERNAL_STATUS = {'complete': 'complete', 'incomplete': 'incomplete', 'unclassified': 'hold', 'hold': 'hold'}
PURPOSE_TYPES = ('EVIDENCE_REQUEST', 'FACT_CHECK', 'REVISIT', 'PRESSURE')
QUESTION_TYPES = ('REQUIREMENT_CHECK', 'FACT_CHECK', 'EVIDENCE_REQUEST', 'FEASIBILITY', 'RISK', 'DIFFERENTIATION')
QUOTE_MAX = 300
TEXT_MAX = 300


# ---------------------------------------------------------------- schema

@lru_cache(maxsize=1)
def bundle() -> dict:
    return json.loads(CONTRACT_PATH.read_text(encoding='utf-8'))


def schema_for(name: str) -> dict:
    b = bundle()
    if name not in b['$defs']:
        raise KeyError(f'unknown contract schema: {name}')
    return {'$schema': b['$schema'], '$defs': b['$defs'], '$ref': f'#/$defs/{name}'}


def validate(name: str, body: Any) -> list[str]:
    """Readable schema errors (empty list = valid)."""
    from jsonschema import Draft202012Validator
    validator = Draft202012Validator(schema_for(name))
    return [f"{'/'.join(map(str, e.absolute_path)) or '<root>'}: {e.message}"
            for e in sorted(validator.iter_errors(body), key=lambda e: list(e.absolute_path))]


# ---------------------------------------------------------------- evidence · meta

def _int_or_none(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _page_of(locator: str) -> int | None:
    import re
    match = re.match(r'(?:page|slide):(\d+)', locator or '')
    return int(match.group(1)) if match else None


def evidence_ref(ref: dict, file_ids: dict[str, str] | None = None) -> dict:
    """PoC {file_id, source_type, locator, quote, section?} → 02 3.3 evidence ref. `file_ids` maps PoC file ids to
    BE project_files ids when they differ (BE path); elementId is the doc.json element id, or the PoC locator."""
    locator = str(ref.get('locator') or ref.get('elementId') or 'unknown')
    file_id = str(ref.get('file_id') or ref.get('fileId') or '')
    if ref.get('be_chunk_id') or ref.get('be_file_id'):  # BE 원문 근거: 이미 BE 파일 id
        file_ids = None
    out = {'fileId': (file_ids or {}).get(file_id, file_id) or 'unknown',
           'fileType': FILE_TYPE.get(str(ref.get('source_type') or ref.get('fileType') or '').upper(), 'ADDITIONAL'),
           'elementId': str(ref.get('element_id') or ref.get('elementId') or locator),
           'page': _int_or_none(ref.get('page')) if ref.get('page') is not None else _page_of(locator),
           'logicalPage': _int_or_none(ref.get('logical_page') or ref.get('logicalPage')),
           'bbox': ref.get('bbox') if isinstance(ref.get('bbox'), list) and len(ref['bbox']) == 4 else None,
           'charStart': _int_or_none(ref.get('char_start')), 'charEnd': _int_or_none(ref.get('char_end')),
           'locator': locator, 'section': (str(ref['section'])[:200] if ref.get('section') else None),
           'quote': (str(ref.get('quote') or '').strip() or '(원문 없음)')[:QUOTE_MAX]}
    return out


def _location(ref: dict, files: dict | None) -> str:
    try:
        from .question_set import location
        return location(ref, files) or str(ref.get('locator') or '')
    except Exception:  # never let a label break a callback
        return str(ref.get('locator') or '')


def _judge_key(item: dict) -> str:
    key = str((item.get('category') or {}).get('key') or item.get('asker') or 'J1')
    return key if key.startswith('J') and key[1:].isdigit() else 'J1'


def _topic_or_none(value) -> str | None:
    text = str(value or '').strip()
    return text[:25] if text else None


def question_meta(item: dict, files: dict | None = None, file_ids: dict[str, str] | None = None) -> dict:
    """계약 추가분 ①: one question-set row → questions[].meta (static columns only)."""
    refs = list(item.get('evidence_refs') or [])[:3]
    gap = item.get('gap') or None
    purpose_type = item.get('purpose_type') if item.get('purpose_type') in PURPOSE_TYPES else None
    question_type = item.get('question_type') if item.get('question_type') in QUESTION_TYPES else None
    category = item.get('category') or {}
    try:
        base = min(5, max(1, int(item.get('base_priority', item.get('priority')) or 3)))
    except (TypeError, ValueError):
        base = 3
    return {
        'topic': _topic_or_none(item.get('topic')),
        'modelAnswer': str(item.get('model_answer') or ''),
        'rationale': str(item.get('rationale') or item.get('purpose') or ''),
        'evidenceRefs': [evidence_ref(ref, file_ids) for ref in refs],
        'locations': [_location(ref, files) for ref in refs],
        'questionType': question_type, 'purposeType': purpose_type,
        'basePriority': base, 'expectedQa': bool(item.get('expected_qa')),
        'criterionKey': str(item.get('criterion_key') or '기타/기타'),
        'itemKey': item.get('item_key') or None, 'crosswalkId': item.get('crosswalk_id') or None,
        'gap': ({'id': str(gap.get('id') or ''), 'status': gap.get('status'), 'requirement': gap.get('requirement'),
                 'reason': gap.get('reason'), 'severity': (str(gap['severity']) if gap.get('severity') is not None else None)}
                if gap and gap.get('status') in ('CONTRADICTED', 'MISSING', 'PARTIAL') else None),
        'category': {'key': str(category.get('key') or item.get('asker') or _judge_key(item)),
                     'name': str(category.get('name') or '')},
        'judgeKey': _judge_key(item), 'confidence': 0.5, 'userIndex': 0.0}


def question_ref(item: dict) -> str:
    """Stable UUID for a pool question (PoC ids are uuid4 already; others are hashed into a uuid5)."""
    raw = str(item.get('question_ref') or item.get('id') or '')
    try:
        return str(uuid.UUID(raw))
    except ValueError:
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f'ptssam:question:{raw or item.get("question_text")}'))


def _origin(item: dict) -> str:
    if item.get('gap'):
        return 'GAP'
    if item.get('expected_qa') or item.get('origin') == 'EXPECTED_QA':
        return 'EXPECTED_QA'
    if item.get('origin') == 'COMMON':
        return 'COMMON'
    return 'ITEM'


def generated_question(item: dict, field_code: str, files: dict | None = None,
                       file_ids: dict[str, str] | None = None) -> dict:
    """One pool question → personaGenerationJobResult.personas[].questions[] (02 5.4 + meta)."""
    meta = question_meta(item, files, file_ids)
    try:
        priority = min(5, max(1, int(item.get('priority') or 3)))
    except (TypeError, ValueError):
        priority = 3
    return {'questionRef': question_ref(item), 'text': str(item.get('question_text') or '')[:TEXT_MAX],
            'topic': meta['topic'],
            'kind': 'MAIN', 'purposeType': meta['purposeType'], 'purpose': str(item.get('purpose') or '')[:200],
            'origin': _origin(item), 'criterionKey': meta['criterionKey'], 'itemKey': meta['itemKey'],
            'priority': priority, 'expertFieldCodes': [field_code], 'evidence': meta['evidenceRefs'],
            'expectedPoints': [p for p in (item.get('expected_points') or []) if p][:5], 'meta': meta}


# ---------------------------------------------------------------- WS events

def feedback_body(feedback: dict | None) -> dict:
    fb = feedback or {}
    return {'summary': str(fb.get('summary') or ''),
            'praiseShort': str(fb.get('praise_short') or fb.get('praiseShort') or '').strip(),
            'improveShort': str(fb.get('improve_short') or fb.get('improveShort') or '').strip(),
            'numericIssues': [{'claim': str(i.get('claim') or ''), 'correct': str(i.get('correct') or ''),
                               'locator': str(i.get('locator') or '')}
                              for i in (fb.get('numeric_issues') or fb.get('numericIssues') or []) if i],
            'weakLogic': [str(x) for x in (fb.get('weak_logic') or fb.get('weakLogic') or [])],
            'suggestions': [str(x) for x in (fb.get('suggestions') or [])]}


def update_status(judgment: dict) -> str:
    """Internal judgment → contract updateStatus (unclassified/judge failure → hold)."""
    return INTERNAL_STATUS.get(str(judgment.get('update_status') or judgment.get('status') or ''), 'hold')


def judgment_update_data(turn_id: str, question_ref_: str, judgment: dict,
                         propagated: Iterable[str] = ()) -> dict:
    """계약 추가분 ②③: judgment.update data. NO_SPEECH/무응답 = incomplete → RED."""
    status = update_status(judgment)
    grade, resolution = STATUS_GRADE[status]
    data = {'turnId': str(turn_id), 'questionRef': str(question_ref_), 'grade': grade, 'resolution': resolution,
            'updateStatus': status,
            'reason': str(judgment.get('rationale') or judgment.get('reason') or {'complete': '해소',
                          'hold': '확인 불가', 'incomplete': '미해소'}[status]),
            'missingPoints': [str(x) for x in judgment.get('missing_points') or []],
            'satisfiedPoints': [str(x) for x in judgment.get('satisfied_points') or []],
            'propagated': [{'questionRef': str(ref), 'grade': 'BLUE'} for ref in propagated]}
    if status != 'complete' or judgment.get('feedback'):
        data['feedback'] = feedback_body(judgment.get('feedback'))
    return data


def followup_added_data(item: dict, parent_ref: str, persona_id) -> dict:
    """계약 추가분 ④: followup.added data from a round follow-up question."""
    purpose_type = item.get('purpose_type') if item.get('purpose_type') in PURPOSE_TYPES else 'REVISIT'
    try:
        priority = min(5, max(1, int(item.get('priority') or 1)))
    except (TypeError, ValueError):
        priority = 1
    return {'questionRef': question_ref(item), 'parentQuestionRef': str(parent_ref), 'personaId': persona_id,
            'text': str(item.get('question_text') or '')[:TEXT_MAX], 'purposeType': purpose_type,
            'purpose': str(item.get('purpose') or '')[:200], 'priority': priority}


def envelope(type_: str, data: dict, seq: int | None = None) -> dict:
    from datetime import datetime, timezone
    body = {'v': 1, 'type': type_, 'ts': datetime.now(timezone.utc).isoformat(timespec='milliseconds'), 'data': data}
    if seq is not None:
        body['seq'] = seq
    return body
