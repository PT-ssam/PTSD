"""질문 세트: the per-project question table built by the judge agents, plus its learning signals.

Columns (사용자 정의, docs/sprint-1123/10-agent-architecture.md §4):
  질문 question_text · 모범답안 model_answer · 근거 rationale · 원문 Doc 내용 evidence_refs[].quote ·
  위치 location (file / locator / section) · 우선순위 priority (1–5, + priority_score 0–1) ·
  분류 category (심사위원) · 유형 question_type · 판정 유무 judgment_status (미판정 / 완료 / 미완료 / 보류) ·
  신뢰도 confidence · 사용자 지수 user_index

Learning signals (doc_store.question_stats → ai_records question_stats):
  신뢰도 confidence  = 1 − (1 − C0)·exp(−field_hits / K_FIELD)      C0 = 0.5 prior; a question that really came up
                       in the field (record_field_feedback) climbs toward 1.
  사용자 지수 user_index = (incomplete + hold·W_HOLD + PRIOR_FAIL) / (asked + PRIOR_N)
                       — the presenter's own history on this question over previous rounds (high = keeps failing).
  priority_score     = W_BASE·base + W_CONF·confidence + W_USER·user_index,   base = (6 − composer priority) / 5
  priority (1–5)     = base priority moved by the last judgment (priority_change): 미완료 −1/−2, 보류 −1,
                       완료 +1/+2, 현장 출제 −1 → used by the round queue (lower = sooner).
                       priority_score only orders questions inside the same band.
Weights: PTSSAM_PRIORITY_WEIGHTS="base,confidence,user" (default 0.6,0.2,0.2).

In-round updates (질문 업데이트 에이전트, rounds.judge_step_judgment):
  완료 complete       → the question is done; pending siblings (same RFP item, same judge) drop one band.
  미완료/보류          → follow-ups are queued first (question_store.add_followups) and pending siblings on the same
                        RFP item rise one band, so the weak area is revisited in the same round.
"""
from __future__ import annotations

import logging
import math
import os
from typing import Iterable

from . import doc_store
from .agent_prompts import QUESTION_TYPE_LABELS, STATUS_LABELS

logger = logging.getLogger('ptssam.question_set')

C0 = 0.5
K_FIELD = 2.0
W_HOLD = 0.6
PRIOR_FAIL = 0.0
PRIOR_N = 1.0
DEFAULT_WEIGHTS = (0.6, 0.2, 0.2)
FIELD_MATCH_MIN = 0.80


def weights() -> tuple[float, float, float]:
    raw = os.environ.get('PTSSAM_PRIORITY_WEIGHTS', '').strip()
    if not raw:
        return DEFAULT_WEIGHTS
    try:
        values = tuple(float(part) for part in raw.split(','))
    except ValueError:
        return DEFAULT_WEIGHTS
    if len(values) != 3 or any(v < 0 for v in values) or sum(values) <= 0:
        return DEFAULT_WEIGHTS
    total = sum(values)
    return tuple(v / total for v in values)  # type: ignore[return-value]


def confidence(field_hits: int) -> float:
    return round(1 - (1 - C0) * math.exp(-max(0, field_hits) / K_FIELD), 4)


def user_index(stats: dict | None) -> float:
    if not stats:
        return 0.0
    asked = max(0, int(stats.get('asked') or 0))
    failed = int(stats.get('incomplete') or 0) + W_HOLD * int(stats.get('hold') or 0)
    return round(min(1.0, (failed + PRIOR_FAIL) / (asked + PRIOR_N)), 4)


def base_score(priority: int | None) -> float:
    try:
        value = min(5, max(1, int(priority or 3)))
    except (TypeError, ValueError):
        value = 3
    return (6 - value) / 5


def priority_score(base_priority: int | None, conf: float, user: float) -> float:
    w_base, w_conf, w_user = weights()
    return round(w_base * base_score(base_priority) + w_conf * conf + w_user * user, 4)


def score_to_priority(score: float) -> int:
    return int(min(5, max(1, math.ceil(round((1 - score) * 5, 6)))))


def priority_change(stats: dict | None) -> tuple[int, str]:
    """(우선순위 이동, 이유). 음수 = 앞당김. 다음 회차가 지난 회차 결과를 실제로 반영하도록 구간을 옮긴다.

    가중합(priority_score)만으로는 기본 3인 질문이 미완료 3번이 쌓여야 한 구간 움직였고, 완료한 질문은
    전혀 뒤로 가지 않았다(12/1 계산). 그래서 마지막 판정과 누적 횟수로 구간을 직접 옮긴다.
      마지막 판정 미완료  -1 (미완료 2회 이상이면 -2)
      마지막 판정 보류    -1
      마지막 판정 완료    +1 (완료 2회 이상이면 +2) — 빼지는 않고 아직 안 물은 질문 뒤로 보낸다
      현장에서 실제 나온 질문(field_hits ≥ 1)  -1 추가"""
    if not stats:
        return 0, ''
    last = stats.get('last_status')
    incomplete, complete = int(stats.get('incomplete') or 0), int(stats.get('complete') or 0)
    change, reasons = 0, []
    if last == 'incomplete':
        change -= 2 if incomplete >= 2 else 1
        reasons.append(f'지난 회차 미완료({incomplete}회)')
    elif last in ('hold', 'unclassified'):
        change -= 1
        reasons.append('지난 회차 보류')
    elif last == 'complete':
        change += 2 if complete >= 2 else 1
        reasons.append(f'지난 회차 완료({complete}회)')
    if int(stats.get('field_hits') or 0) >= 1:
        change -= 1
        reasons.append('현장 출제')
    return change, ' · '.join(reasons)


def effective_priority(base_priority: int | None, stats: dict | None) -> int:
    try:
        base = min(5, max(1, int(base_priority or 3)))
    except (TypeError, ValueError):
        base = 3
    return min(5, max(1, base + priority_change(stats)[0]))


def judgment_status(stats: dict | None) -> str:
    return STATUS_LABELS.get((stats or {}).get('last_status'), '미판정')


def location(ref: dict, files: dict | None = None) -> str:
    """'제안서 p.12 · 3.2 장애 복구' style label for one evidence ref."""
    from .proposals import KIND_LABEL, _locator_label, _split_locator
    base, _ = _split_locator(str(ref.get('locator') or ''))
    parts = [KIND_LABEL.get(ref.get('source_type'), ref.get('source_type') or ''),
             _locator_label(base, None)]
    if ref.get('section'):
        parts.append(str(ref['section'])[:40])
    if files and ref.get('file_id') in files:
        parts.insert(0, files[ref['file_id']])
    return ' · '.join(part for part in parts if part)


def enrich(questions: Iterable[dict], stats: dict[str, dict]) -> list[dict]:
    """Questions with the live learning columns (confidence, user_index, priority_score, effective priority,
    judgment_status). `base_priority` (the composer's) is kept; `priority` becomes the effective band."""
    result = []
    for raw in questions:
        item = dict(raw)
        row = stats.get(item.get('id')) or {}
        base = item.get('base_priority', item.get('priority'))
        conf = confidence(int(row.get('field_hits') or 0))
        user = user_index(row)
        score = priority_score(base, conf, user)
        change, reason = priority_change(row)
        item.update(base_priority=base, confidence=conf, user_index=user, priority_score=score,
                    priority=effective_priority(base, row), priority_change=change, priority_reason=reason,
                    judgment_status=judgment_status(row),
                    judgment_counts={key: int(row.get(key) or 0) for key in ('asked', 'complete', 'incomplete', 'hold')},
                    field_hits=int(row.get('field_hits') or 0))
        result.append(item)
    return result


def apply_learning(project_id: str | None, questions: list[dict]) -> list[dict]:
    """Round start: pool questions re-banded by confidence + user_index, highest score first. Never raises."""
    if not project_id:
        return questions
    try:
        enriched = enrich(questions, doc_store.question_stats(project_id))
    except Exception:
        logger.exception('question-set learning signals unavailable for %s; using composer priorities', project_id)
        return questions
    order = {item['id']: index for index, item in enumerate(questions)}
    return sorted(enriched, key=lambda item: (item['priority'], -item['priority_score'], order[item['id']]))


def public_row(item: dict, files: dict | None = None) -> dict:
    """One 질문 세트 row as shown in the UI / API (Korean labels next to the codes)."""
    refs = list(item.get('evidence_refs') or [])
    judge = item.get('category') or {}
    return {
        'id': item['id'], 'question': item.get('question_text'), 'model_answer': item.get('model_answer') or '',
        'rationale': item.get('rationale') or item.get('purpose') or '',
        'source_quotes': [str(ref.get('quote') or '')[:400] for ref in refs],
        'locations': [location(ref, files) for ref in refs],
        'priority': item.get('priority'), 'priority_score': item.get('priority_score'),
        'base_priority': item.get('base_priority'), 'priority_change': item.get('priority_change', 0),
        'priority_reason': item.get('priority_reason', ''),
        'category': {'key': judge.get('key') or item.get('asker'), 'name': judge.get('name') or ''},
        'question_type': item.get('question_type'),
        'question_type_label': QUESTION_TYPE_LABELS.get(item.get('question_type'), item.get('question_type') or ''),
        'judgment_status': item.get('judgment_status', '미판정'), 'judgment_counts': item.get('judgment_counts', {}),
        'confidence': item.get('confidence'), 'user_index': item.get('user_index'),
        'field_hits': item.get('field_hits', 0), 'expected_qa': bool(item.get('expected_qa')),
        'item_key': item.get('item_key'), 'crosswalk_id': item.get('crosswalk_id'),
        'criterion_key': item.get('criterion_key'), 'origin': item.get('origin', 'AGENT'),
    }


def question_set(project_id: str, analysis: dict, files: dict | None = None) -> dict:
    stats = doc_store.question_stats(project_id)
    rows = [public_row(item, files) for item in enrich(analysis.get('questions') or [], stats)]
    rows.sort(key=lambda row: (row['priority'] or 5, -(row['priority_score'] or 0)))
    return {'project_id': project_id, 'pipeline': analysis.get('pipeline', 'legacy'), 'count': len(rows),
            'weights': dict(zip(('base', 'confidence', 'user'), weights())), 'questions': rows,
            'expected_qa': [row for row in rows if row['expected_qa']]}


# ---------------------------------------------------------------- 현장 피드백 → 신뢰도

def record_field_feedback(project_id: str, analysis: dict, texts: list[str], source: str | None = None) -> list[dict]:
    """Questions that actually came up in a real review. Each text is matched to the closest pool question
    (cosine ≥ FIELD_MATCH_MIN over the project's question index); a match raises that question's field_hits
    (→ 신뢰도 → 우선순위). Unmatched texts are kept as field questions for the next analysis."""
    from .embeddings import configured_embedding_provider
    from .mariadb_vector_store import open_vector_store
    texts = [text.strip() for text in texts if text and text.strip()][:50]
    if not texts:
        return []
    known = {item['id']: item for item in analysis.get('questions') or []}
    provider = configured_embedding_provider()
    store = open_vector_store(namespace=analysis.get('question_namespace') or f'pq:{project_id}',
                              model_id=provider.model_id, dimensions=provider.dimensions, kind='QUESTION',
                              project_id=project_id)
    results = []
    for text, vector in zip(texts, provider.embed(texts), strict=True):
        matches = store.query(vector=vector.vector, filters={}, limit=1)
        match = matches[0] if matches else None
        question_id = (match.get('metadata') or {}).get('question_id') if match else None
        score = float(match['score']) if match else None
        if question_id in known and score is not None and score >= FIELD_MATCH_MIN:
            doc_store.add_field_hit(project_id, question_id, known[question_id].get('question_text', ''))
        else:
            question_id = None
        doc_store.add_field_question(project_id, text, question_id, score, source)
        results.append({'text': text, 'matched_question_id': question_id, 'score': score,
                        'matched_question': known.get(question_id, {}).get('question_text') if question_id else None})
    return results


# ---------------------------------------------------------------- in-round priority updates

def sibling_ids(state: dict, current: dict) -> list[str]:
    """Pending pool questions on the same RFP item (or, without an item, the same criterion parent) by the
    same judge — the ones whose priority moves after this judgment."""
    from .question_generation import criterion_parent
    asked = {turn.get('question_id') for turn in state.get('turns', [])}
    status = state.get('question_status', {})
    item_key = current.get('item_key')
    parent = criterion_parent(str(current.get('criterion_key') or ''))
    result = []
    for item in state.get('questions', []):
        if item['id'] == current['id'] or item['id'] in asked or status.get(item['id']) not in (None, 'pending'):
            continue
        if item.get('origin') == 'DYNAMIC' or item.get('asker') != current.get('asker'):
            continue
        same = (item_key and item.get('item_key') == item_key) or \
            (not item_key and criterion_parent(str(item.get('criterion_key') or '')) == parent)
        if same:
            result.append(item['id'])
    return result


def shifted_scores(state: dict, ids: list[str], delta_band: int) -> dict[str, float]:
    """New queue scores for `ids`, moved `delta_band` priority bands (−1 = sooner, +1 = later), clamped 1..5."""
    from .question_store import POOL_SCORE_BAND
    by_id = {item['id']: item for item in state.get('questions', [])}
    scores = {}
    for qid in ids:
        item = by_id.get(qid)
        if not item or item.get('queue_score') is None:
            continue
        old = float(item['queue_score'])
        band = int(old // POOL_SCORE_BAND)
        new_band = min(5, max(1, band + delta_band))
        if new_band != band:
            scores[qid] = old + (new_band - band) * POOL_SCORE_BAND
    return scores
